/* Lampboard's Mac side, as plain C functions for Go to call. */
#ifndef LAMPBOARD_MAC_H
#define LAMPBOARD_MAC_H

#include <stdbool.h>
#include <stdint.h>

/* Runs the app's main loop. Call it on the main thread. It never returns. */
void lb_run_app(void);

/* Starts watching focus, sleep and the screen lock, and shows the menu bar icon.
   Safe from any thread, once the main loop runs. */
void lb_start(void);
void lb_stop(void);

/* CoreMIDI. lb_midi_run needs a thread of its own and returns after lb_midi_stop.
   prefixes is a list of port names, one per line. */
void lb_midi_run(const char *prefixes);
void lb_midi_rescan(void);
void lb_midi_stop(void);
void lb_midi_send(const uint8_t *bytes, int length);

bool lb_can_post(void);
void lb_ask_post(void);
bool lb_key_held(void);
void lb_key(uint16_t code, bool down, uint64_t flags);
void lb_media_key(int key);
void lb_scroll(int lines);

/* The caller frees the text these return. */
char *lb_app_ids(void);

/* These return NULL when it worked, or an error kind. */
const char *lb_launch(const char *bundle, bool again);
const char *lb_close_window(void);
const char *lb_power(bool restart);
const char *lb_volume(int steps);
const char *lb_login_item(const char *what);

void lb_notify(const char *text, const char *button);
void lb_ask_notifications(void);
void lb_confirm(const char *text);
void lb_hide_confirm(void);
void lb_tray(const char *status, bool paused, bool halted, bool editor, bool healthy);
void lb_allow_sleep(void);

#endif
