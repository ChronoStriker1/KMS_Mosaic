#ifndef OPTIONS_H
#define OPTIONS_H

#include <stdbool.h>

#include <mpv/client.h>

typedef enum { ROT_0 = 0, ROT_90 = 90, ROT_180 = 180, ROT_270 = 270 } rotation_t;
typedef enum {
    VISIBILITY_MODE_NEITHER = 0,
    VISIBILITY_MODE_NO_VIDEO,
    VISIBILITY_MODE_NO_TERMINAL,
} visibility_mode_t;

enum {
    KMS_MOSAIC_DEFAULT_PANE_COUNT = 2,
    KMS_MOSAIC_MAX_PANE_COUNT = 64,
    KMS_MOSAIC_SLOT_PANE_BASE = 0,
    KMS_MOSAIC_SLOT_PANE_A = KMS_MOSAIC_SLOT_PANE_BASE + 0,
    KMS_MOSAIC_SLOT_PANE_B = KMS_MOSAIC_SLOT_PANE_BASE + 1,
    KMS_MOSAIC_SLOT_PANE_C = KMS_MOSAIC_SLOT_PANE_BASE + 2,
    KMS_MOSAIC_SLOT_PANE_D = KMS_MOSAIC_SLOT_PANE_BASE + 3,
    KMS_MOSAIC_SLOT_VIDEO = KMS_MOSAIC_SLOT_PANE_A
};

typedef struct {
    const char *path;
    const char **opts;
    int nopts;
    int cap;
} video_item;

typedef struct {
    bool enabled;
    video_item *videos;
    int video_count;
    int video_cap;
    const char *playlist_path;
    const char *playlist_ext;
    const char *playlist_fifo;
    const char *mpv_out_path;
    const char *panscan;
    int video_rotate;
    int watchdog_sec;
    const char *sync_group;
    const char **mpv_opts;
    int n_mpv_opts;
    int cap_mpv_opts;
} pane_media_config;

typedef struct {
    const char *video_path;
    video_item *videos;
    int video_count;
    int video_cap;
    const char *playlist_path;
    const char *playlist_ext;
    const char *connector_opt;
    int mode_w, mode_h;
    int mode_hz;
    rotation_t rotation;
    int font_px;
    const char *font_path;
    int right_frac_pct;
    int pane_split_pct;
    int video_frac_pct;
    const char *split_tree_spec;
    const char **pane_cmds;
    pane_media_config *pane_media;
    int pane_cap;
    const char *pane_a_cmd;
    const char *pane_b_cmd;
    const char *pane_c_cmd;
    const char *pane_d_cmd;
    int pane_count;
    bool list_connectors;
    bool no_video;
    bool no_panes;
    visibility_mode_t visibility_mode;
    bool gl_test;
    bool diag;
    bool loop_file;
    bool loop_playlist;
    bool shuffle;
    bool show_osd;
    int osd_pane;
    bool loop_flag;
    int video_rotate;
    const char *panscan;
    bool no_config;
    bool smooth;
    bool atomic_nonblock;
    bool gl_finish;
    bool use_atomic;
    int layout_mode;
    int fs_cycle_sec;
    int fullscreen_pane;
    bool fullscreen_cycle;
    int transition_ms;
    int *roles;
    int role_cap;
    bool roles_set;
    bool unified_pane_model;
    const char **mpv_opts;
    int n_mpv_opts;
    int cap_mpv_opts;
    const char *config_file;
    const char *save_config_file;
    bool save_config_default;
    const char *mpv_out_path;
    const char *playlist_fifo;
    char **owned_config_args;
    int owned_config_argc;
    char **owned_merged_argv;
} options_t;

void parse_mode(const char *s, int *w, int *h, int *hz);
rotation_t parse_rot(const char *s);
visibility_mode_t parse_visibility_mode(const char *s);
const char *visibility_mode_name(visibility_mode_t mode);
int parse_layout_mode(const char *s);
const char *layout_mode_name(int mode);
bool parse_roles_string(const char *s, int *roles, int role_count);
bool options_pane_hidden(const options_t *opt, int pane_index);
void push_video(options_t *opt, const char *path);
void push_pane_video(pane_media_config *pane_media, const char *path);
void push_video_opt(video_item *vi, const char *kv);
void push_pane_mpv_opt(pane_media_config *pane_media, const char *kv);
const char *trim(char *s);
void parse_playlist_ext(options_t *opt, const char *file);
char **tokenize_file(const char *path, int *argc_out);
enum {
    OPTIONS_PARSE_OK = 0,
    OPTIONS_PARSE_ERROR = 1,
    OPTIONS_PARSE_HELP = 2
};

int options_parse_cli(options_t *opt, int argc, char **argv, int *debug);
void options_destroy(options_t *opt);
const char *default_config_path(void);
void save_config(const options_t *opt, const char *path);

#endif
