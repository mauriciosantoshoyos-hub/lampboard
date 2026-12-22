#include "alsa.h"

#include <alsa/asoundlib.h>
#include <stdlib.h>
#include <string.h>

struct lb_midi {
    snd_seq_t *in, *out;            /* separate handles, because each is used by its own thread */
    snd_midi_event_t *decoder, *encoder;
    int in_port, out_port;
    int client, port;               /* the controller, or -1 */
};

static void quiet(const char *f, int l, const char *fn, int e, const char *fmt, ...) {
    (void)f; (void)l; (void)fn; (void)e; (void)fmt;
}

static int open_side(snd_seq_t **seq, int direction, unsigned caps, const char *name) {
    int port;
    if (snd_seq_open(seq, "default", direction, 0) < 0) { *seq = NULL; return -1; }
    snd_seq_set_client_name(*seq, "Lampboard");
    port = snd_seq_create_simple_port(*seq, name, caps, SND_SEQ_PORT_TYPE_MIDI_GENERIC | SND_SEQ_PORT_TYPE_APPLICATION);
    return port;
}

lb_midi *lb_open(void) {
    lb_midi *m = calloc(1, sizeof *m);
    if (!m) return NULL;
    snd_lib_error_set_handler(quiet);
    m->client = m->port = -1;
    m->in_port = open_side(&m->in, SND_SEQ_OPEN_DUPLEX, SND_SEQ_PORT_CAP_WRITE | SND_SEQ_PORT_CAP_SUBS_WRITE, "in");
    m->out_port = open_side(&m->out, SND_SEQ_OPEN_OUTPUT, SND_SEQ_PORT_CAP_READ | SND_SEQ_PORT_CAP_SUBS_READ, "out");
    if (m->in_port < 0 || m->out_port < 0 ||
        snd_midi_event_new(LB_CHUNK, &m->decoder) < 0 || snd_midi_event_new(LB_CHUNK, &m->encoder) < 0 ||
        snd_seq_connect_from(m->in, m->in_port, SND_SEQ_CLIENT_SYSTEM, SND_SEQ_PORT_SYSTEM_ANNOUNCE) < 0) {
        lb_close(m);
        return NULL;
    }
    snd_midi_event_no_status(m->decoder, 1);
    return m;
}

void lb_close(lb_midi *m) {
    if (!m) return;
    if (m->decoder) snd_midi_event_free(m->decoder);
    if (m->encoder) snd_midi_event_free(m->encoder);
    if (m->in) snd_seq_close(m->in);
    if (m->out) snd_seq_close(m->out);
    free(m);
}

int lb_list(lb_midi *m, lb_port *ports, int max) {
    snd_seq_client_info_t *client;
    snd_seq_port_info_t *port;
    const unsigned need = SND_SEQ_PORT_CAP_READ | SND_SEQ_PORT_CAP_SUBS_READ | SND_SEQ_PORT_CAP_WRITE | SND_SEQ_PORT_CAP_SUBS_WRITE;
    int n = 0;
    snd_seq_client_info_alloca(&client);
    snd_seq_port_info_alloca(&port);
    snd_seq_client_info_set_client(client, -1);
    while (n < max && snd_seq_query_next_client(m->in, client) >= 0) {
        int id = snd_seq_client_info_get_client(client);
        snd_seq_port_info_set_client(port, id);
        snd_seq_port_info_set_port(port, -1);
        while (n < max && snd_seq_query_next_port(m->in, port) >= 0) {
            if ((snd_seq_port_info_get_capability(port) & need) != need) continue;
            ports[n].client = id;
            ports[n].port = snd_seq_port_info_get_port(port);
            snprintf(ports[n].client_name, LB_NAME, "%s", snd_seq_client_info_get_name(client));
            snprintf(ports[n].port_name, LB_NAME, "%s", snd_seq_port_info_get_name(port));
            n++;
        }
    }
    return n;
}

int lb_attach(lb_midi *m, int client, int port) {
    if (snd_seq_connect_from(m->in, m->in_port, client, port) < 0) return -1;
    if (snd_seq_connect_to(m->out, m->out_port, client, port) < 0) {
        snd_seq_disconnect_from(m->in, m->in_port, client, port);
        return -1;
    }
    m->client = client;
    m->port = port;
    return 0;
}

void lb_detach(lb_midi *m) {
    if (m->client >= 0) {
        snd_seq_disconnect_from(m->in, m->in_port, m->client, m->port);
        snd_seq_disconnect_to(m->out, m->out_port, m->client, m->port);
    }
    m->client = m->port = -1;
}

int lb_next(lb_midi *m, unsigned char *buffer, int size, int *length, int timeout_ms) {
    snd_seq_event_t *event = NULL;
    *length = 0;
    if (snd_seq_event_input_pending(m->in, 1) <= 0) {
        struct pollfd fds[4];
        int n = snd_seq_poll_descriptors(m->in, fds, 4, POLLIN);
        if (poll(fds, n, timeout_ms) == 0) return LB_NOTHING;
    }
    int got = snd_seq_event_input(m->in, &event);
    if (got == -ENOSPC) return LB_PORTS;    /* events were lost, so look at everything again */
    if (got == -EAGAIN || got == -EINTR || !event) return LB_NOTHING;
    if (got < 0) return LB_FAILED;
    switch (event->type) {
    case SND_SEQ_EVENT_PORT_START:
    case SND_SEQ_EVENT_PORT_CHANGE:
        return LB_PORTS;
    case SND_SEQ_EVENT_PORT_EXIT:
        if (event->data.addr.client == m->client && event->data.addr.port == m->port) return LB_GONE;
        return LB_PORTS;
    case SND_SEQ_EVENT_CLIENT_EXIT:
        if (event->data.addr.client == m->client) return LB_GONE;
        return LB_NOTHING;
    case SND_SEQ_EVENT_SYSEX:
        if (event->data.ext.len > (unsigned)size) return LB_NOTHING;
        memcpy(buffer, event->data.ext.ptr, event->data.ext.len);
        *length = event->data.ext.len;
        return LB_BYTES;
    }
    long n = snd_midi_event_decode(m->decoder, buffer, size, event);
    if (n <= 0) return LB_NOTHING;
    *length = n;
    return LB_BYTES;
}

int lb_send(lb_midi *m, const unsigned char *bytes, int length) {
    while (length > 0) {
        snd_seq_event_t event;
        snd_seq_ev_clear(&event);
        long used = snd_midi_event_encode(m->encoder, bytes, length, &event);
        if (used <= 0) { snd_midi_event_reset_encode(m->encoder); return used < 0 ? used : -EINVAL; }
        bytes += used;
        length -= used;
        if (event.type == SND_SEQ_EVENT_NONE) continue;
        snd_seq_ev_set_source(&event, m->out_port);
        snd_seq_ev_set_subs(&event);
        snd_seq_ev_set_direct(&event);
        int sent = snd_seq_event_output_direct(m->out, &event);
        if (sent < 0) return sent;
    }
    return 0;
}

const char *lb_reason(int error) { return snd_strerror(error); }
