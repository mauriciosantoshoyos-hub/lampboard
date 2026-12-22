/* The ALSA sequencer, cut down to what Lampboard needs. */
#ifndef LAMPBOARD_ALSA_H
#define LAMPBOARD_ALSA_H

#define LB_NAME 128
#define LB_CHUNK 4096

/* What lb_next found. */
enum { LB_NOTHING, LB_BYTES, LB_PORTS, LB_GONE, LB_FAILED };

typedef struct lb_midi lb_midi;
typedef struct {
    int client, port;
    char client_name[LB_NAME], port_name[LB_NAME];
} lb_port;

lb_midi *lb_open(void);
void lb_close(lb_midi *m);
/* Lists the ports that can be both read and written, in the system's order. */
int lb_list(lb_midi *m, lb_port *ports, int max);
int lb_attach(lb_midi *m, int client, int port);
void lb_detach(lb_midi *m);
/* Waits for the next event. Only one thread may call this. */
int lb_next(lb_midi *m, unsigned char *buffer, int size, int *length, int timeout_ms);
/* Sends whole MIDI messages. Only one thread may call this at a time. Returns 0,
   or a negative number that lb_reason puts in words. */
int lb_send(lb_midi *m, const unsigned char *bytes, int length);
const char *lb_reason(int error);

#endif
