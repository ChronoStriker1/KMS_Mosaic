#define _GNU_SOURCE
#include "pty_reader.h"

#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <sys/eventfd.h>
#include <unistd.h>

#define PTY_READER_CAPACITY (1024 * 1024)
#define PTY_READER_CLOSED_RECHECK_MS 250

struct pty_reader {
    pthread_t thread;
    pthread_mutex_t lock;
    pthread_cond_t space;
    int pty_fd;
    int wake_fd;
    int stop_fd;
    char *fill;
    char *drain;
    size_t fill_len;
    bool stopping;
    bool closed;
};

static void *pty_reader_main(void *arg) {
    pty_reader *r = arg;
    char chunk[4096];
    for (;;) {
        pthread_mutex_lock(&r->lock);
        while (r->fill_len == PTY_READER_CAPACITY && !r->stopping) {
            pthread_cond_wait(&r->space, &r->lock);
        }
        bool stopping = r->stopping;
        size_t space = PTY_READER_CAPACITY - r->fill_len;
        pthread_mutex_unlock(&r->lock);
        if (stopping) return NULL;

        struct pollfd pfds[2] = {
            {.fd = r->pty_fd, .events = POLLIN},
            {.fd = r->stop_fd, .events = POLLIN},
        };
        if (poll(pfds, 2, -1) < 0) continue;
        if (pfds[1].revents) return NULL;

        ssize_t n = read(r->pty_fd, chunk, space < sizeof(chunk) ? space : sizeof(chunk));
        if (n < 0 && (errno == EINTR || errno == EAGAIN)) continue;

        pthread_mutex_lock(&r->lock);
        if (n > 0) {
            memcpy(r->fill + r->fill_len, chunk, (size_t)n);
            r->fill_len += (size_t)n;
        } else {
            r->closed = true;
        }
        pthread_mutex_unlock(&r->lock);
        eventfd_write(r->wake_fd, 1);
        if (n <= 0) break;
    }
    struct pollfd stop = {.fd = r->stop_fd, .events = POLLIN};
    for (int wait_ms = 5; poll(&stop, 1, wait_ms) <= 0;) {
        eventfd_write(r->wake_fd, 1);
        wait_ms = wait_ms * 2 < PTY_READER_CLOSED_RECHECK_MS ? wait_ms * 2 : PTY_READER_CLOSED_RECHECK_MS;
    }
    return NULL;
}

static void pty_reader_free(pty_reader *r) {
    if (r->wake_fd >= 0) close(r->wake_fd);
    if (r->stop_fd >= 0) close(r->stop_fd);
    free(r->fill);
    free(r->drain);
    pthread_cond_destroy(&r->space);
    pthread_mutex_destroy(&r->lock);
    free(r);
}

pty_reader *pty_reader_start(int pty_fd) {
    pty_reader *r = calloc(1, sizeof(*r));
    if (!r) return NULL;
    pthread_mutex_init(&r->lock, NULL);
    pthread_cond_init(&r->space, NULL);
    r->pty_fd = pty_fd;
    r->wake_fd = eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC);
    r->stop_fd = eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC);
    r->fill = malloc(PTY_READER_CAPACITY);
    r->drain = malloc(PTY_READER_CAPACITY);
    if (r->wake_fd < 0 || r->stop_fd < 0 || !r->fill || !r->drain) {
        pty_reader_free(r);
        return NULL;
    }

    sigset_t all, previous;
    sigfillset(&all);
    pthread_sigmask(SIG_SETMASK, &all, &previous);
    int rc = pthread_create(&r->thread, NULL, pty_reader_main, r);
    pthread_sigmask(SIG_SETMASK, &previous, NULL);
    if (rc != 0) {
        pty_reader_free(r);
        errno = rc;
        return NULL;
    }
    pthread_setname_np(r->thread, "pty-reader");
    return r;
}

void pty_reader_stop(pty_reader *r) {
    if (!r) return;
    pthread_mutex_lock(&r->lock);
    r->stopping = true;
    pthread_cond_signal(&r->space);
    pthread_mutex_unlock(&r->lock);
    eventfd_write(r->stop_fd, 1);
    pthread_join(r->thread, NULL);
    pty_reader_free(r);
}

int pty_reader_wake_fd(const pty_reader *r) {
    return r ? r->wake_fd : -1;
}

void pty_reader_wake(pty_reader *r) {
    eventfd_write(r->wake_fd, 1);
}

bool pty_reader_finished(pty_reader *r) {
    pthread_mutex_lock(&r->lock);
    bool finished = r->closed && r->fill_len == 0;
    pthread_mutex_unlock(&r->lock);
    return finished;
}

size_t pty_reader_take(pty_reader *r, const char **data) {
    eventfd_t ignored;
    eventfd_read(r->wake_fd, &ignored);
    pthread_mutex_lock(&r->lock);
    char *filled = r->fill;
    size_t len = r->fill_len;
    r->fill = r->drain;
    r->drain = filled;
    r->fill_len = 0;
    pthread_cond_signal(&r->space);
    pthread_mutex_unlock(&r->lock);
    *data = filled;
    return len;
}
