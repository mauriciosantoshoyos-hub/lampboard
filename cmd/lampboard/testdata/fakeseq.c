/* A pretend /dev/snd/seq with an APC mini mk2 on client 36, for tests without
   MIDI hardware. Load it with LD_PRELOAD. It logs what's written to it in the
   file FAKESEQ_LOG names, answers the introduction message, and presses pad-1-1
   whenever pad-8-1 lights up. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>
#include <sound/asequencer.h>
static struct { int fd, far, client, ports; struct snd_seq_client_info info; } h[8];
static int count; static pthread_mutex_t m = PTHREAD_MUTEX_INITIALIZER;
static FILE *out(void) { static FILE *f; if (!f) { f = fopen(getenv("FAKESEQ_LOG"), "a"); setvbuf(f, 0, _IOLBF, 0); } return f; }
static int find(int fd) { for (int i = 0; i < count; i++) if (h[i].fd == fd) return i; return -1; }
static int opened(void) {
    int s[2]; if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, s)) return -1;
    pthread_mutex_lock(&m); int i = count++; memset(&h[i], 0, sizeof h[i]); h[i].fd = s[0]; h[i].far = s[1]; h[i].client = 128 + i; pthread_mutex_unlock(&m);
    fprintf(out(), "open client %d\n", h[i].client); return s[0];
}
#define OPEN(NAME) int NAME(const char *p, int fl, ...) { va_list a; va_start(a, fl); int mode = va_arg(a, int); va_end(a); \
    if (strstr(p, "/dev/snd/seq")) return opened(); \
    static int (*real)(const char *, int, ...); if (!real) real = dlsym(RTLD_NEXT, #NAME); return real(p, fl, mode); }
OPEN(open) OPEN(open64)
static void deliver(int client, struct snd_seq_event *e, const unsigned char *ext, int len) {
    unsigned char b[8192] = {0}; memcpy(b, e, sizeof *e); int n = sizeof *e;
    if (len) { memcpy(b + n, ext, len); n += (len + 27) / 28 * 28; }
    for (int i = 0; i < count; i++) if (h[i].client == client) send(h[i].far, b, n, MSG_DONTWAIT);
}
int ioctl(int fd, unsigned long r, ...) {
    va_list a; va_start(a, r); void *p = va_arg(a, void *); va_end(a);
    int i = find(fd);
    if (i < 0) { static int (*real)(int, unsigned long, ...); if (!real) real = dlsym(RTLD_NEXT, "ioctl"); return real(fd, r, p); }
    switch (_IOC_NR(r)) {
    case _IOC_NR(SNDRV_SEQ_IOCTL_PVERSION): *(int *)p = SNDRV_PROTOCOL_VERSION(1, 0, 2); return 0;
    case _IOC_NR(SNDRV_SEQ_IOCTL_CLIENT_ID): *(int *)p = h[i].client; return 0;
    case _IOC_NR(SNDRV_SEQ_IOCTL_GET_CLIENT_INFO): *(struct snd_seq_client_info *)p = h[i].info; ((struct snd_seq_client_info *)p)->client = h[i].client; return 0;
    case _IOC_NR(SNDRV_SEQ_IOCTL_SET_CLIENT_INFO): h[i].info = *(struct snd_seq_client_info *)p; return 0;
    case _IOC_NR(SNDRV_SEQ_IOCTL_CREATE_PORT): ((struct snd_seq_port_info *)p)->addr.port = h[i].ports++; return 0;
    case _IOC_NR(SNDRV_SEQ_IOCTL_SUBSCRIBE_PORT): { struct snd_seq_port_subscribe *s = p; fprintf(out(), "subscribe %d:%d -> %d:%d\n", s->sender.client, s->sender.port, s->dest.client, s->dest.port); return 0; }
    case _IOC_NR(SNDRV_SEQ_IOCTL_QUERY_NEXT_CLIENT): { struct snd_seq_client_info *c = p; if (c->client >= 36) { errno = ENOENT; return -1; } memset(c, 0, sizeof *c); c->client = 36; strcpy(c->name, "APC mini mk2"); return 0; }
    case _IOC_NR(SNDRV_SEQ_IOCTL_QUERY_NEXT_PORT): { struct snd_seq_port_info *q = p; int n = (signed char)q->addr.port + 1; if (q->addr.client != 36 || n > 1) { errno = ENOENT; return -1; }
        memset(q, 0, sizeof *q); q->addr.client = 36; q->addr.port = n; strcpy(q->name, n ? "APC mini mk2 Notes" : "APC mini mk2 Control"); q->capability = 0x7f; return 0; }
    }
    return 0;
}
ssize_t write(int fd, const void *p, size_t n) {
    static ssize_t (*real)(int, const void *, size_t); if (!real) real = dlsym(RTLD_NEXT, "write");
    int i = find(fd); if (i < 0) return real(fd, p, n);
    const unsigned char *b = p; size_t at = 0;
    while (at + sizeof(struct snd_seq_event) <= n) {
        struct snd_seq_event e; memcpy(&e, b + at, sizeof e); at += sizeof e;
        fprintf(out(), "from %d:%d to %d:%d queue %d type %d ", h[i].client, e.source.port, e.dest.client, e.dest.port, e.queue, e.type);
        if ((e.flags & SNDRV_SEQ_EVENT_LENGTH_MASK) == SNDRV_SEQ_EVENT_LENGTH_VARIABLE) {
            int len = e.data.ext.len; for (int k = 0; k < len; k++) fprintf(out(), "%02X ", b[at + k]);
            if (len > 4 && b[at + 4] == 0x60) {
                unsigned char re[] = {0xF0,0x47,0x7F,0x4F,0x61,0,9,10,20,30,40,50,60,70,80,90,0xF7};
                struct snd_seq_event back = {0}; back.type = SNDRV_SEQ_EVENT_SYSEX; back.flags = SNDRV_SEQ_EVENT_LENGTH_VARIABLE; back.source.client = 36; back.data.ext.len = sizeof re; deliver(h[i].client - 1, &back, re, sizeof re);
            }
            at += len;
        } else if (e.type == 6 || e.type == 7) {
            fprintf(out(), "ch %d note %d vel %d", e.data.note.channel, e.data.note.note, e.data.note.velocity);
            if (e.data.note.note == 0 && e.data.note.velocity > 0) {
                struct snd_seq_event press = {0}; press.type = SNDRV_SEQ_EVENT_NOTEON; press.source.client = 36; press.data.note.note = 56; press.data.note.velocity = 127; deliver(h[i].client - 1, &press, 0, 0);
            }
        }
        fprintf(out(), "\n");
    }
    return n;
}
int __open_2(const char *p, int fl) { return open(p, fl, 0); }
