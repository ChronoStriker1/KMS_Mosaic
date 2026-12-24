#ifndef PTY_READER_H
#define PTY_READER_H

#include <stddef.h>

typedef struct pty_reader pty_reader;

pty_reader *pty_reader_start(int pty_fd);
void pty_reader_stop(pty_reader *r);
int pty_reader_wake_fd(const pty_reader *r);
size_t pty_reader_take(pty_reader *r, const char **data);

#endif
