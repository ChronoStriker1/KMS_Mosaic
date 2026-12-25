#define _GNU_SOURCE

#include "media.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include <EGL/egl.h>
#include <GLES2/gl2.h>

enum {
    MEDIA_OBSERVE_PLAYLIST_POS = 1,
    MEDIA_OBSERVE_PLAYLIST_COUNT,
    MEDIA_OBSERVE_PAUSE,
    MEDIA_OBSERVE_TITLE,
    MEDIA_OBSERVE_TIME_POS,
};

static double media_now_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}

static void media_update_wakeup(void *ctx) {
    media_ctx *m = (media_ctx *)ctx;
    if (!m) return;
    char one = 'x';
    if (m->wakeup_fd[1] >= 0) {
        ssize_t n = write(m->wakeup_fd[1], &one, 1);
        if (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK) {
            perror("media wakeup write");
        }
    }
}

static void *media_noop_fence_sync(GLenum condition, GLbitfield flags) {
    (void)condition;
    (void)flags;
    return NULL;
}

static void *media_get_proc_address(void *ctx, const char *name) {
    (void)ctx;
    if (name) {
        /* libmpv 0.40 calls glFenceSync in ra_gl_ctx_submit_frame and appends
         * to vsync_fences, which is only drained in ra_gl_ctx_swap_buffers
         * (never called by the libmpv render API; upstream mpv #17217).
         * Returning NULL from a no-op stub keeps GLES3 loader checks happy
         * while preventing unbounded GLsync leaks; hiding glBufferStorage
         * keeps host-mapped PBOs from relying on those fences. */
        if (strcmp(name, "glFenceSync") == 0) return (void *)media_noop_fence_sync;
        if (strcmp(name, "glBufferStorage") == 0 ||
            strcmp(name, "glBufferStorageEXT") == 0) {
            return NULL;
        }
    }
    return (void *)eglGetProcAddress(name);
}

static int media_key_matches(const char *kv, const char *key) {
    const char *eq = strchr(kv, '=');
    if (!eq) return 0;
    size_t kl = (size_t)(eq - kv);
    return kl == strlen(key) && strncmp(kv, key, kl) == 0;
}

static bool media_option_list_has_key(const char *const *opts, int count, const char *key) {
    for (int i = 0; i < count; ++i) {
        if (media_key_matches(opts[i], key)) return true;
    }
    return false;
}

static bool media_user_set_option(const options_t *opt, const pane_media_config *pane_media,
                                  const char *key) {
    if (opt && media_option_list_has_key(opt->mpv_opts, opt->n_mpv_opts, key)) return true;
    if (pane_media && media_option_list_has_key(pane_media->mpv_opts, pane_media->n_mpv_opts, key)) return true;
    return false;
}

static void media_free_owned_node(mpv_node *node) {
    if (!node) return;
    if (node->format == MPV_FORMAT_STRING) {
        free(node->u.string);
        node->u.string = NULL;
        return;
    }
    if (node->format != MPV_FORMAT_NODE_ARRAY && node->format != MPV_FORMAT_NODE_MAP) return;
    mpv_node_list *list = node->u.list;
    if (!list) return;
    for (int i = 0; i < list->num; ++i) {
        media_free_owned_node(&list->values[i]);
        if (node->format == MPV_FORMAT_NODE_MAP) {
            free(list->keys[i]);
        }
    }
    free(list->values);
    free(list->keys);
    free(list);
    node->u.list = NULL;
}

static void media_log_timestamp(char *buf, size_t buf_size) {
    if (!buf || buf_size == 0) return;
    struct timespec ts;
    struct tm tm;
    clock_gettime(CLOCK_REALTIME, &ts);
    localtime_r(&ts.tv_sec, &tm);
    snprintf(buf, buf_size, "%04d-%02d-%02d %02d:%02d:%02d.%03ld",
             tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday,
             tm.tm_hour, tm.tm_min, tm.tm_sec, ts.tv_nsec / 1000000L);
}

static const char *media_end_reason_name(mpv_end_file_reason reason) {
    switch (reason) {
        case MPV_END_FILE_REASON_EOF: return "eof";
        case MPV_END_FILE_REASON_STOP: return "stop";
        case MPV_END_FILE_REASON_QUIT: return "quit";
        case MPV_END_FILE_REASON_ERROR: return "error";
        case MPV_END_FILE_REASON_REDIRECT: return "redirect";
        default: return "unknown";
    }
}

static void media_log_event(media_ctx *m, const char *event_name, int64_t playlist_entry_id,
                            const char *path, const mpv_event_end_file *end_file) {
    if (!m || !m->mpv_out || !event_name) return;
    char timestamp[64];
    media_log_timestamp(timestamp, sizeof(timestamp));
    fprintf(m->mpv_out, "%s\tevent=%s", timestamp, event_name);
    if (playlist_entry_id >= 0) {
        fprintf(m->mpv_out, "\tplaylist_entry_id=%lld", (long long)playlist_entry_id);
    }
    if (path && *path) fprintf(m->mpv_out, "\tpath=%s", path);
    if (end_file) {
        fprintf(m->mpv_out, "\treason=%s", media_end_reason_name(end_file->reason));
        if (end_file->error != MPV_ERROR_SUCCESS) {
            fprintf(m->mpv_out, "\terror=%s", mpv_error_string(end_file->error));
        }
    }
    fputc('\n', m->mpv_out);
    fflush(m->mpv_out);
}

static bool media_handle_property_change(media_ctx *m, const mpv_event *ev) {
    if (!m || !ev || ev->event_id != MPV_EVENT_PROPERTY_CHANGE) return false;
    mpv_event_property *prop = ev->data;
    if (!prop) return false;
    switch (ev->reply_userdata) {
        case MEDIA_OBSERVE_PLAYLIST_POS:
            m->osd_playlist_pos = prop->data ? *(int64_t *)prop->data : 0;
            break;
        case MEDIA_OBSERVE_PLAYLIST_COUNT:
            m->osd_playlist_count = prop->data ? *(int64_t *)prop->data : 0;
            break;
        case MEDIA_OBSERVE_PAUSE:
            m->osd_paused = prop->data ? *(int *)prop->data : 0;
            break;
        case MEDIA_OBSERVE_TITLE: {
            const char *title = prop->data ? (const char *)prop->data : NULL;
            if ((title && m->osd_title && strcmp(title, m->osd_title) == 0) ||
                (!title && !m->osd_title)) {
                return false;
            }
            char *next = title ? strdup(title) : NULL;
            if (title && !next) return false;
            free(m->osd_title);
            m->osd_title = next;
            break;
        }
        case MEDIA_OBSERVE_TIME_POS:
            if (prop->data) m->last_progress_sec = media_now_sec();
            return false;
        default:
            return false;
    }
    m->osd_revision++;
    return true;
}

static void media_apply_option_list(media_ctx *m, const char *const *opts, int count,
                                    bool *user_set_hwdec, bool *user_set_vsync,
                                    bool *user_set_keepaspect, bool *user_set_rotate,
                                    bool *user_set_panscan, bool *user_set_interpolation,
                                    bool *user_set_tscale, bool *user_set_eflush,
                                    bool *user_set_shader_cache,
                                    bool *user_set_keep_open,
                                    bool *user_set_prefetch_playlist,
                                    bool *user_set_load_scripts) {
    for (int i = 0; i < count; i++) {
        const char *kv = opts[i];
        const char *eq = strchr(kv, '=');
        if (!eq) continue;
        char key[128];
        size_t kl = (size_t)(eq - kv);
        if (kl >= sizeof(key)) kl = sizeof(key) - 1;
        memcpy(key, kv, kl);
        key[kl] = '\0';
        const char *value = eq + 1;
        mpv_set_option_string(m->mpv, key, value);
        if (strcmp(key, "hwdec") == 0) *user_set_hwdec = true;
        if (media_key_matches(kv, "video-sync")) *user_set_vsync = true;
        else if (media_key_matches(kv, "keepaspect")) *user_set_keepaspect = true;
        else if (media_key_matches(kv, "video-rotate")) *user_set_rotate = true;
        else if (media_key_matches(kv, "panscan")) *user_set_panscan = true;
        else if (media_key_matches(kv, "interpolation")) *user_set_interpolation = true;
        else if (media_key_matches(kv, "tscale")) *user_set_tscale = true;
        else if (media_key_matches(kv, "opengl-early-flush")) *user_set_eflush = true;
        else if (media_key_matches(kv, "gpu-shader-cache")) *user_set_shader_cache = true;
        else if (media_key_matches(kv, "keep-open")) *user_set_keep_open = true;
        else if (media_key_matches(kv, "prefetch-playlist")) *user_set_prefetch_playlist = true;
        else if (media_key_matches(kv, "load-scripts")) *user_set_load_scripts = true;
    }
}

static void media_apply_options(media_ctx *m, const options_t *opt, const pane_media_config *pane_media,
                                const media_decode_device *decode) {
    mpv_set_option_string(m->mpv, "gpu-hwdec-interop", "vaapi");
    if (decode->path) mpv_set_option_string(m->mpv, "vaapi-device", decode->path);
    bool user_set_hwdec = false;
    bool user_set_vsync = false;
    bool user_set_keepaspect = false;
    bool user_set_rotate = false;
    bool user_set_panscan = false;
    bool user_set_interpolation = false;
    bool user_set_tscale = false;
    bool user_set_eflush = false;
    bool user_set_shader_cache = false;
    bool user_set_keep_open = false;
    bool user_set_prefetch_playlist = false;
    bool user_set_load_scripts = false;
    media_apply_option_list(m, opt->mpv_opts, opt->n_mpv_opts,
                            &user_set_hwdec, &user_set_vsync, &user_set_keepaspect,
                            &user_set_rotate, &user_set_panscan, &user_set_interpolation,
                            &user_set_tscale, &user_set_eflush, &user_set_shader_cache,
                            &user_set_keep_open,
                            &user_set_prefetch_playlist, &user_set_load_scripts);
    if (pane_media && pane_media->n_mpv_opts > 0) {
        media_apply_option_list(m, pane_media->mpv_opts, pane_media->n_mpv_opts,
                                &user_set_hwdec, &user_set_vsync, &user_set_keepaspect,
                                &user_set_rotate, &user_set_panscan, &user_set_interpolation,
                                &user_set_tscale, &user_set_eflush, &user_set_shader_cache,
                                &user_set_keep_open,
                                &user_set_prefetch_playlist, &user_set_load_scripts);
    }
    if (pane_media && pane_media->sync_group && *pane_media->sync_group) {
        mpv_set_option_string(m->mpv, "pause", "yes");
    }

    if (!user_set_hwdec) mpv_set_option_string(m->mpv, "hwdec", "vaapi");
    mpv_set_option_string(m->mpv, "audio", "no");
    mpv_set_option_string(m->mpv, "aid", "no");
    if (!user_set_shader_cache) mpv_set_option_string(m->mpv, "gpu-shader-cache", "yes");
    if (!user_set_keep_open) mpv_set_option_string(m->mpv, "keep-open", "no");
    if (opt->loop_file || opt->loop_flag) mpv_set_option_string(m->mpv, "loop-file", "inf");
    mpv_set_option_string(m->mpv, "loop-playlist", "yes");
    if (!user_set_prefetch_playlist) mpv_set_option_string(m->mpv, "prefetch-playlist", "yes");
    if (!user_set_load_scripts) mpv_set_option_string(m->mpv, "load-scripts", "no");
    if (!user_set_load_scripts) {
        static const char *const builtin_script_opts[] = {
            "ytdl",
            "osc",
            "load-stats-overlay",
            "load-console",
            "load-select",
            "load-positioning",
            "load-commands",
            "load-auto-profiles",
        };
        for (size_t i = 0; i < sizeof(builtin_script_opts) / sizeof(builtin_script_opts[0]); ++i) {
            if (!media_user_set_option(opt, pane_media, builtin_script_opts[i])) {
                mpv_set_option_string(m->mpv, builtin_script_opts[i], "no");
            }
        }
    }
    if (opt->shuffle) mpv_set_option_string(m->mpv, "shuffle", "yes");
    if (!user_set_vsync) mpv_set_option_string(m->mpv, "video-sync", "display-resample");
    if (!user_set_keepaspect) mpv_set_option_string(m->mpv, "keepaspect", "yes");
    int rotate_value = (pane_media && pane_media->video_rotate >= 0) ? pane_media->video_rotate : opt->video_rotate;
    const char *panscan_value = (pane_media && pane_media->panscan) ? pane_media->panscan : opt->panscan;

    if (rotate_value >= 0 && !user_set_rotate) {
        char buf[16];
        snprintf(buf, sizeof(buf), "%d", rotate_value);
        mpv_set_option_string(m->mpv, "video-rotate", buf);
    }
    if (panscan_value && !user_set_panscan) mpv_set_option_string(m->mpv, "panscan", panscan_value);
    if (opt->smooth) {
        if (!user_set_interpolation) mpv_set_option_string(m->mpv, "interpolation", "no");
        if (!user_set_tscale) mpv_set_option_string(m->mpv, "tscale", "linear");
        if (!user_set_eflush) mpv_set_option_string(m->mpv, "opengl-early-flush", "yes");
    }
}

static mpv_node media_string_node(const char *str) {
    return (mpv_node){.format = MPV_FORMAT_STRING, .u.string = strdup(str)};
}

static mpv_node media_list_node(mpv_format format) {
    return (mpv_node){.format = format, .u.list = calloc(1, sizeof(mpv_node_list))};
}

static void media_node_put(mpv_node *node, const char *key, mpv_node value) {
    mpv_node_list *list = node->u.list;
    list->values = realloc(list->values, sizeof(mpv_node) * (list->num + 1));
    list->values[list->num] = value;
    if (key) {
        list->keys = realloc(list->keys, sizeof(char *) * (list->num + 1));
        list->keys[list->num] = strdup(key);
    }
    list->num++;
}

static void media_queue_command(media_ctx *m, mpv_node command) {
    if (m->queued_count == m->queued_cap) {
        m->queued_cap = m->queued_cap ? m->queued_cap * 2 : 64;
        m->queued = realloc(m->queued, sizeof(mpv_node) * (size_t)m->queued_cap);
    }
    m->queued[m->queued_count++] = command;
}

static void media_queue_loadfile(media_ctx *m, const char *path, const char *flags, const mpv_node *options) {
    mpv_node command = media_list_node(MPV_FORMAT_NODE_MAP);
    media_node_put(&command, "name", media_string_node("loadfile"));
    media_node_put(&command, "url", media_string_node(path));
    media_node_put(&command, "flags", media_string_node(flags));
    if (options) media_node_put(&command, "options", *options);
    media_queue_command(m, command);
}

static void media_queue_line(media_ctx *m, const char *line) {
    char *dup = strdup(line);
    if (!dup) return;
    char *p = (char *)trim(dup);
    if (*p == '#' || *p == '\0') {
        free(dup);
        return;
    }
    char *bar = strchr(p, '|');
    if (!bar) {
        media_queue_loadfile(m, p, "append-play", NULL);
    } else {
        *bar = '\0';
        mpv_node options = media_list_node(MPV_FORMAT_NODE_MAP);
        for (char *tok = strtok(bar + 1, ","); tok; tok = strtok(NULL, ",")) {
            char *kv = (char *)trim(tok);
            char *eq = strchr(kv, '=');
            if (!eq) continue;
            *eq = '\0';
            media_node_put(&options, trim(kv), media_string_node(trim(eq + 1)));
        }
        media_queue_loadfile(m, p, "append-play", &options);
    }
    free(dup);
}

static void media_send_queued(media_ctx *m) {
    while (m->queued_next < m->queued_count) {
        int rc = mpv_command_node_async(m->mpv, 0, &m->queued[m->queued_next]);
        if (rc == MPV_ERROR_EVENT_QUEUE_FULL) return;
        if (rc < 0) fprintf(stderr, "warning: mpv refused a playlist command: %s\n", mpv_error_string(rc));
        media_free_owned_node(&m->queued[m->queued_next++]);
    }
    free(m->queued);
    m->queued = NULL;
    m->queued_next = m->queued_count = m->queued_cap = 0;
}

static void media_load_inputs_source(media_ctx *m, const options_t *opt, const pane_media_config *pane_media) {
    const char *playlist_path = pane_media ? pane_media->playlist_path : opt->playlist_path;
    const char *playlist_ext = pane_media ? pane_media->playlist_ext : opt->playlist_ext;
    video_item *videos = pane_media ? pane_media->videos : opt->videos;
    int video_count = pane_media ? pane_media->video_count : opt->video_count;

    if (playlist_path) {
        mpv_node command = media_list_node(MPV_FORMAT_NODE_ARRAY);
        media_node_put(&command, NULL, media_string_node("loadlist"));
        media_node_put(&command, NULL, media_string_node(playlist_path));
        media_node_put(&command, NULL, media_string_node("replace"));
        media_queue_command(m, command);
    } else if (playlist_ext) {
        int loaded = 0;
        FILE *f = fopen(playlist_ext, "r");
        if (f) {
            char *line = NULL;
            size_t cap = 0;
            ssize_t n;
            while ((n = getline(&line, &cap, f)) != -1) {
                while (n > 0 && (line[n - 1] == '\n' || line[n - 1] == '\r')) line[--n] = '\0';
                media_queue_line(m, line);
                loaded++;
            }
            free(line);
            fclose(f);
        }
        if (loaded == 0) {
            fprintf(stderr, "warning: playlist-ext empty or unreadable: %s\n", playlist_ext);
        }
    } else {
        for (int vi = 0; vi < video_count; ++vi) {
            const video_item *item = &videos[vi];
            const char *flags = vi == 0 ? "replace" : "append";
            if (item->nopts == 0) {
                media_queue_loadfile(m, item->path, flags, NULL);
                continue;
            }
            mpv_node options = media_list_node(MPV_FORMAT_NODE_MAP);
            for (int oi = 0; oi < item->nopts; ++oi) {
                const char *kv = item->opts[oi];
                const char *eq = strchr(kv, '=');
                if (!eq) continue;
                char *key = strndup(kv, (size_t)(eq - kv));
                media_node_put(&options, key, media_string_node(eq + 1));
                free(key);
            }
            media_queue_loadfile(m, item->path, flags, &options);
        }
    }
    if (opt->shuffle) {
        mpv_node command = media_list_node(MPV_FORMAT_NODE_ARRAY);
        media_node_put(&command, NULL, media_string_node("playlist-shuffle"));
        media_queue_command(m, command);
    }
    media_send_queued(m);
}

void media_handle_wakeup(media_ctx *m, bool debug, int *mpv_needs_render) {
    uint64_t tmp;
    while (read(m->wakeup_fd[0], &tmp, sizeof(tmp)) > 0) {}
    for (;;) {
        mpv_event *ev = mpv_wait_event(m->mpv, 0);
        if (!ev || ev->event_id == MPV_EVENT_NONE) break;
        if (ev->event_id == MPV_EVENT_LOG_MESSAGE) {
            mpv_event_log_message *lm = ev->data;
            if (debug) fprintf(stderr, "mpv[%s]: %s", lm->prefix, lm->text);
            if (m->mpv_out) {
                fprintf(m->mpv_out, "[%s] %s", lm->prefix, lm->text);
                fflush(m->mpv_out);
            }
        } else if (ev->event_id == MPV_EVENT_START_FILE) {
            mpv_event_start_file *start_file = ev->data;
            if (debug) fprintf(stderr, "mpv: START_FILE\n");
            media_log_event(m, "START_FILE",
                            start_file ? start_file->playlist_entry_id : -1,
                            NULL, NULL);
            m->file_loaded = false;
        } else if (ev->event_id == MPV_EVENT_FILE_LOADED) {
            if (debug) fprintf(stderr, "mpv: FILE_LOADED\n");
            media_log_event(m, "FILE_LOADED", -1, NULL, NULL);
            m->last_progress_sec = media_now_sec();
            m->file_loaded = true;
            *mpv_needs_render = 1;
        } else if (ev->event_id == MPV_EVENT_VIDEO_RECONFIG) {
            if (debug) fprintf(stderr, "mpv: VIDEO_RECONFIG\n");
            if (m->mpv_out) {
                fprintf(m->mpv_out, "VIDEO_RECONFIG\n");
                fflush(m->mpv_out);
            }
            *mpv_needs_render = 1;
        } else if (ev->event_id == MPV_EVENT_END_FILE) {
            mpv_event_end_file *end_file = ev->data;
            if (debug) fprintf(stderr, "mpv: END_FILE\n");
            media_log_event(m, "END_FILE", -1, NULL, end_file);
        } else if (ev->event_id == MPV_EVENT_PROPERTY_CHANGE) {
            if (media_handle_property_change(m, ev)) *mpv_needs_render = 1;
        }
    }
    media_send_queued(m);
    int flags = mpv_render_context_update(m->mpv_gl);
    if (flags & MPV_RENDER_UPDATE_FRAME) {
        *mpv_needs_render = 1;
        if (debug) fprintf(stderr, "mpv: UPDATE_FRAME\n");
    }
}

void media_handle_playlist_fifo(media_ctx *m, char *pfifo_buf, int *pfifo_len) {
    if (*pfifo_len >= 1023) *pfifo_len = 0;
    ssize_t r = read(m->playlist_fifo_fd, pfifo_buf + *pfifo_len, (size_t)(1024 - *pfifo_len - 1));
    if (r > 0) {
        *pfifo_len += (int)r;
        pfifo_buf[*pfifo_len] = '\0';
        char *start = pfifo_buf;
        char *nl;
        while ((nl = strchr(start, '\n')) != NULL) {
            *nl = '\0';
            media_queue_line(m, start);
            start = nl + 1;
        }
        media_send_queued(m);
        *pfifo_len = (int)(pfifo_buf + *pfifo_len - start);
        if (*pfifo_len >= 1023) {
            *pfifo_len = 0;
        } else {
            memmove(pfifo_buf, start, (size_t)*pfifo_len);
        }
    } else if (r == 0) {
        close(m->playlist_fifo_fd);
        if (m->playlist_fifo_path) {
            m->playlist_fifo_fd = open(m->playlist_fifo_path, O_RDONLY | O_NONBLOCK);
        } else {
            m->playlist_fifo_fd = -1;
        }
    }
}

bool media_should_use(const options_t *opt) {
    if (!opt || opt->no_video) return false;
    if (opt->video_count > 0 || opt->playlist_path || opt->playlist_ext) return true;
    return false;
}

bool media_should_use_pane(const pane_media_config *pane_media) {
    if (!pane_media || !pane_media->enabled) return false;
    if (pane_media->video_count > 0 || pane_media->playlist_path || pane_media->playlist_ext) return true;
    return false;
}

static bool media_init_source(media_ctx *m, const options_t *opt, const pane_media_config *pane_media,
                              const media_decode_device *decode, bool debug) {
    if (!m || !opt) return false;
    memset(m, 0, sizeof(*m));
    m->wakeup_fd[0] = -1;
    m->wakeup_fd[1] = -1;
    m->playlist_fifo_fd = -1;
    m->playlist_fifo_path = pane_media ? pane_media->playlist_fifo : opt->playlist_fifo;

    if (pane_media) {
        if (!media_should_use_pane(pane_media)) return false;
    } else if (!media_should_use(opt)) {
        return false;
    }
    const char *disable_env = getenv("KMS_MPV_DISABLE");
    if (disable_env && (*disable_env == '1' || *disable_env == 'y' || *disable_env == 'Y')) {
        fprintf(stderr, "Debug: KMS_MPV_DISABLE set; skipping mpv setup.\n");
        return false;
    }

    if (pipe2(m->wakeup_fd, O_NONBLOCK | O_CLOEXEC) < 0) {
        perror("pipe2");
        exit(1);
    }
    m->mpv = mpv_create();
    if (!m->mpv) {
        fprintf(stderr, "mpv_create failed\n");
        exit(1);
    }

    mpv_set_option_string(m->mpv, "vo", "libmpv");
    const char *glver = (const char *)glGetString(GL_VERSION);
    if (glver && strstr(glver, "OpenGL ES")) mpv_set_option_string(m->mpv, "opengl-es", "yes");
    media_apply_options(m, opt, pane_media, decode);
    if (debug) mpv_request_log_messages(m->mpv, "debug");
    if (mpv_initialize(m->mpv) < 0) {
        fprintf(stderr, "mpv_initialize failed\n");
        exit(1);
    }
    mpv_observe_property(m->mpv, MEDIA_OBSERVE_PLAYLIST_POS, "playlist-pos", MPV_FORMAT_INT64);
    mpv_observe_property(m->mpv, MEDIA_OBSERVE_PLAYLIST_COUNT, "playlist-count", MPV_FORMAT_INT64);
    mpv_observe_property(m->mpv, MEDIA_OBSERVE_PAUSE, "pause", MPV_FORMAT_FLAG);
    mpv_observe_property(m->mpv, MEDIA_OBSERVE_TITLE, "media-title", MPV_FORMAT_STRING);
    mpv_observe_property(m->mpv, MEDIA_OBSERVE_TIME_POS, "time-pos", MPV_FORMAT_DOUBLE);
    m->last_progress_sec = media_now_sec();

    int adv = 1;
    m->decode_display = (mpv_opengl_drm_params_v2){
        .fd = -1, .crtc_id = -1, .connector_id = -1, .atomic_request_ptr = NULL, .render_fd = decode->fd,
    };
    mpv_render_param params[] = {
        { MPV_RENDER_PARAM_API_TYPE, (void *)MPV_RENDER_API_TYPE_OPENGL },
        { MPV_RENDER_PARAM_OPENGL_INIT_PARAMS,
          &(mpv_opengl_init_params){ .get_proc_address = media_get_proc_address, .get_proc_address_ctx = NULL } },
        { MPV_RENDER_PARAM_ADVANCED_CONTROL, &adv },
        { decode->fd >= 0 ? MPV_RENDER_PARAM_DRM_DISPLAY_V2 : MPV_RENDER_PARAM_INVALID, &m->decode_display },
        { 0 }
    };
    if (mpv_render_context_create(&m->mpv_gl, m->mpv, params) < 0) {
        fprintf(stderr, "mpv_render_context_create failed\n");
        exit(1);
    }
    mpv_render_context_set_update_callback(m->mpv_gl, media_update_wakeup, m);
    mpv_set_wakeup_callback(m->mpv, media_update_wakeup, m);

    media_load_inputs_source(m, opt, pane_media);

    const char *mpv_out_path = pane_media ? pane_media->mpv_out_path : opt->mpv_out_path;
    if (mpv_out_path) {
        m->mpv_out = fopen(mpv_out_path, "w");
        if (!m->mpv_out) perror("mpv-out");
    }
    if (m->playlist_fifo_path) {
        mkfifo(m->playlist_fifo_path, 0666);
        m->playlist_fifo_fd = open(m->playlist_fifo_path, O_RDONLY | O_NONBLOCK);
        if (m->playlist_fifo_fd < 0) perror("playlist-fifo");
    }
    return true;
}

bool media_init(media_ctx *m, const options_t *opt, const media_decode_device *decode, bool debug) {
    return media_init_source(m, opt, NULL, decode, debug);
}

bool media_init_pane(media_ctx *m, const options_t *opt, const pane_media_config *pane_media,
                     const media_decode_device *decode, bool debug) {
    return media_init_source(m, opt, pane_media, decode, debug);
}

bool media_restart(media_ctx *m) {
    if (!m || !m->mpv) return false;
    int64_t index = m->osd_playlist_pos >= 0 ? m->osd_playlist_pos : 0;
    char index_text[32];
    snprintf(index_text, sizeof(index_text), "%lld", (long long)index);
    const char *command[] = {"playlist-play-index", index_text, NULL};
    int rc = mpv_command_async(m->mpv, 0, command);
    if (rc < 0) return false;
    m->last_progress_sec = media_now_sec();
    m->last_watchdog_check_sec = m->last_progress_sec;
    m->restart_count++;
    return true;
}

bool media_set_paused(media_ctx *m, bool paused) {
    if (!m || !m->mpv) return false;
    const char *command[] = {"set", "pause", paused ? "yes" : "no", NULL};
    return mpv_command_async(m->mpv, 0, command) >= 0;
}

bool media_watchdog_poll(media_ctx *m, int timeout_sec) {
    if (!m || !m->mpv || timeout_sec <= 0 || m->osd_paused || m->osd_playlist_count <= 0) return false;
    double now = media_now_sec();
    if (now - m->last_watchdog_check_sec < 1.0) return false;
    m->last_watchdog_check_sec = now;
    if (m->last_progress_sec <= 0.0 || now - m->last_progress_sec < timeout_sec) return false;
    return media_restart(m);
}

void media_shutdown(media_ctx *m) {
    if (!m) return;
    if (m->mpv_gl) mpv_render_context_free(m->mpv_gl);
    m->mpv_gl = NULL;
    if (m->mpv) mpv_terminate_destroy(m->mpv);
    m->mpv = NULL;
    for (int i = m->queued_next; i < m->queued_count; ++i) media_free_owned_node(&m->queued[i]);
    free(m->queued);
    m->queued = NULL;
    m->queued_next = m->queued_count = m->queued_cap = 0;
    if (m->mpv_out) fclose(m->mpv_out);
    m->mpv_out = NULL;
    if (m->playlist_fifo_fd >= 0) close(m->playlist_fifo_fd);
    m->playlist_fifo_fd = -1;
    m->playlist_fifo_path = NULL;
    free(m->osd_title);
    m->osd_title = NULL;
    if (m->wakeup_fd[0] >= 0) close(m->wakeup_fd[0]);
    if (m->wakeup_fd[1] >= 0) close(m->wakeup_fd[1]);
    m->wakeup_fd[0] = -1;
    m->wakeup_fd[1] = -1;
}
