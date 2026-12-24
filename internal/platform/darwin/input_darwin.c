// The parts of the Mac side in plain C: MIDI, keys, scrolling, volume and power.

#include <ApplicationServices/ApplicationServices.h>
#include <CoreAudio/CoreAudio.h>
#include <CoreMIDI/CoreMIDI.h>
#include <pthread.h>

#include "_cgo_export.h"
#include "mac.h"

// MIDI. Everything here except lb_midi_send runs on the thread in lb_midi_run,
// because CoreMIDI reports plugging in only to the thread that made the client.

static MIDIClientRef client;
static MIDIPortRef inPort, outPort;
static MIDIEndpointRef source, destination;
static CFRunLoopRef midiLoop;
static const char *wanted;
static pthread_mutex_t midiLock = PTHREAD_MUTEX_INITIALIZER; // guards destination and midiLoop

static bool nameFits(MIDIEndpointRef endpoint) {
    CFStringRef name = NULL;
    char text[256];
    bool fits = false;
    if (MIDIObjectGetStringProperty(endpoint, kMIDIPropertyDisplayName, &name) != noErr || !name) return false;
    if (CFStringGetCString(name, text, sizeof text, kCFStringEncodingUTF8)) {
        for (const char *p = wanted; *p && !fits;) {
            size_t n = strcspn(p, "\n");
            fits = n > 0 && strncmp(text, p, n) == 0;
            p += n + (p[n] == '\n');
        }
    }
    CFRelease(name);
    return fits;
}

static bool offline(MIDIEndpointRef endpoint) {
    SInt32 off = 0;
    return MIDIObjectGetIntegerProperty(endpoint, kMIDIPropertyOffline, &off) == noErr && off;
}

static void setDestination(MIDIEndpointRef d) {
    pthread_mutex_lock(&midiLock);
    destination = d;
    pthread_mutex_unlock(&midiLock);
}

static void detach(void) {
    if (!source) return;
    MIDIPortDisconnectSource(inPort, source);
    source = 0;
    setDestination(0);
    goPulled();
}

// Opens the first controller that fits, or lets go of one that's gone.
static void look(void) {
    MIDIEndpointRef in = 0, out = 0;
    int fits = 0;
    bool still = false;
    for (ItemCount i = 0; i < MIDIGetNumberOfSources(); i++) {
        MIDIEndpointRef e = MIDIGetSource(i);
        if (offline(e) || !nameFits(e)) continue;
        if (!in) in = e;
        still = still || e == source;
        fits++;
    }
    if (source && !still) detach();
    if (source || !in) return;
    for (ItemCount i = 0; i < MIDIGetNumberOfDestinations() && !out; i++) {
        MIDIEndpointRef e = MIDIGetDestination(i);
        if (!offline(e) && nameFits(e)) out = e;
    }
    if (!out || MIDIPortConnectSource(inPort, in, NULL) != noErr) return;
    source = in;
    setDestination(out);
    goPlugged(fits);
}

static void changed(const MIDINotification *message, void *unused) {
    if (message->messageID == kMIDIMsgSetupChanged) look();
}

static void received(const MIDIPacketList *list, void *unused, void *unused2) {
    const MIDIPacket *packet = &list->packet[0];
    for (UInt32 i = 0; i < list->numPackets; i++) {
        goBytes((void *)packet->data, packet->length);
        packet = MIDIPacketNext(packet);
    }
}

static void rescan(void *unused) {
    detach();
    look();
}

void lb_midi_run(const char *prefixes) {
    wanted = prefixes;
    if (MIDIClientCreate(CFSTR("Lampboard"), changed, NULL, &client) != noErr) return;
    MIDIInputPortCreate(client, CFSTR("in"), received, NULL, &inPort);
    MIDIOutputPortCreate(client, CFSTR("out"), &outPort);
    pthread_mutex_lock(&midiLock);
    midiLoop = CFRunLoopGetCurrent();
    pthread_mutex_unlock(&midiLock);
    look();
    // A run loop with nothing to wait for ends at once, so give it a timer that never fires.
    CFRunLoopTimerRef forever = CFRunLoopTimerCreateWithHandler(NULL, 1e10, 1e10, 0, 0, ^(CFRunLoopTimerRef t) { (void)t; });
    CFRunLoopAddTimer(midiLoop, forever, kCFRunLoopDefaultMode);
    CFRunLoopRun();
    CFRelease(forever);
    MIDIClientDispose(client);
}

static CFRunLoopRef loop(void) {
    pthread_mutex_lock(&midiLock);
    CFRunLoopRef l = midiLoop;
    pthread_mutex_unlock(&midiLock);
    return l;
}

void lb_midi_rescan(void) {
    CFRunLoopRef l = loop();
    if (!l) return;
    CFRunLoopPerformBlock(l, kCFRunLoopDefaultMode, ^{ rescan(NULL); });
    CFRunLoopWakeUp(l);
}

void lb_midi_stop(void) {
    CFRunLoopRef l = loop();
    if (l) CFRunLoopStop(l);
}

void lb_midi_send(const uint8_t *bytes, int length) {
    Byte space[1024];
    MIDIPacketList *list = (MIDIPacketList *)space;
    pthread_mutex_lock(&midiLock);
    if (destination) {
        MIDIPacket *packet = MIDIPacketListInit(list);
        packet = MIDIPacketListAdd(list, sizeof space, packet, 0, length, bytes);
        if (packet) MIDISend(outPort, destination, list);
    }
    pthread_mutex_unlock(&midiLock);
}

// Keys. Events come from a private source, so the keys Lampboard sends don't
// show up as held in the hardware state that lb_key_held reads.

bool lb_can_post(void) { return CGPreflightPostEventAccess(); }
void lb_ask_post(void) { CGRequestPostEventAccess(); }

bool lb_key_held(void) {
    const CGEventFlags modifiers = kCGEventFlagMaskShift | kCGEventFlagMaskControl | kCGEventFlagMaskAlternate | kCGEventFlagMaskCommand;
    if (CGEventSourceFlagsState(kCGEventSourceStateHIDSystemState) & modifiers) return true;
    for (CGKeyCode code = 0; code < 128; code++) {
        if (code == 57) continue; // Caps Lock reads as down for as long as it's on
        if (CGEventSourceKeyState(kCGEventSourceStateHIDSystemState, code)) return true;
    }
    return false;
}

// What a real keyboard adds to these keys. Without it, macOS ignores its own
// shortcuts that use them, such as Control and an arrow for switching desktops.
static CGEventFlags extra(CGKeyCode code) {
    switch (code) {
    case 123: case 124: case 125: case 126: // the arrows
        return kCGEventFlagMaskSecondaryFn | kCGEventFlagMaskNumericPad;
    case 122: case 120: case 99: case 118: case 96: case 97: case 98: case 100: case 101: case 109: case 103: case 111: // F1 to F12
    case 105: case 107: case 113: case 106: case 64: case 79: case 80: case 90: // F13 to F20
    case 114: case 115: case 116: case 117: case 119: case 121: // Help, Home, Page Up, Delete, End, Page Down
        return kCGEventFlagMaskSecondaryFn;
    }
    return 0;
}

void lb_key(uint16_t code, bool down, uint64_t flags) {
    CGEventSourceRef from = CGEventSourceCreate(kCGEventSourceStatePrivate);
    CGEventRef event = CGEventCreateKeyboardEvent(from, code, down);
    if (event) {
        CGEventSetFlags(event, flags | extra(code));
        CGEventPost(kCGHIDEventTap, event);
        CFRelease(event);
    }
    if (from) CFRelease(from);
}

void lb_scroll(int lines) {
    CGEventRef event = CGEventCreateScrollWheelEvent(NULL, kCGScrollEventUnitLine, 1, lines);
    if (!event) return;
    CGEventPost(kCGHIDEventTap, event);
    CFRelease(event);
}

// Volume

const char *lb_volume(int steps) {
    AudioObjectPropertyAddress output = {kAudioHardwarePropertyDefaultOutputDevice, kAudioObjectPropertyScopeGlobal, kAudioObjectPropertyElementMain};
    AudioObjectID device = kAudioObjectUnknown;
    UInt32 size = sizeof device;
    if (AudioObjectGetPropertyData(kAudioObjectSystemObject, &output, 0, NULL, &size, &device) != noErr || device == kAudioObjectUnknown) return "no_audio_output";
    // 'vmvc' is the virtual main volume, which moves every channel together.
    AudioObjectPropertyAddress main = {'vmvc', kAudioDevicePropertyScopeOutput, kAudioObjectPropertyElementMain};
    Boolean settable = false;
    if (!AudioObjectHasProperty(device, &main) || AudioObjectIsPropertySettable(device, &main, &settable) != noErr || !settable) return "no_volume_control";
    Float32 now = 0;
    size = sizeof now;
    if (AudioObjectGetPropertyData(device, &main, 0, NULL, &size, &now) != noErr) return "no_volume_control";
    Float32 next = now + steps / 100.0f;
    if (next < 0) next = 0;
    if (next > 1) next = 1;
    return AudioObjectSetPropertyData(device, &main, 0, NULL, sizeof next, &next) == noErr ? NULL : "no_volume_control";
}

// Shut Down and Reboot: an Apple event to loginwindow, the same as the Apple menu's.

const char *lb_power(bool restart) {
    const char target[] = "com.apple.loginwindow";
    AEAddressDesc address;
    AppleEvent event, reply;
    if (AECreateDesc(typeApplicationBundleID, target, sizeof target - 1, &address) != noErr) return "service_failed";
    OSErr made = AECreateAppleEvent(kCoreEventClass, restart ? kAERestart : kAEShutDown, &address, kAutoGenerateReturnID, kAnyTransactionID, &event);
    AEDisposeDesc(&address);
    if (made != noErr) return "service_failed";
    OSStatus sent = AESendMessage(&event, &reply, kAENoReply, kAEDefaultTimeout);
    AEDisposeDesc(&event);
    return sent == noErr ? NULL : "service_failed";
}

// Closing a window. Accessibility gives the window in front and its close button.

static CFTypeRef part(CFTypeRef of, CFStringRef name) {
    CFTypeRef found = NULL;
    return of && AXUIElementCopyAttributeValue((AXUIElementRef)of, name, &found) == kAXErrorSuccess ? found : NULL;
}

const char *lb_close_window(void) {
    CFTypeRef system = AXUIElementCreateSystemWide();
    CFTypeRef app = part(system, kAXFocusedApplicationAttribute);
    CFTypeRef window = part(app, kAXFocusedWindowAttribute);
    CFTypeRef close = part(window, kAXCloseButtonAttribute);
    bool ok = close && AXUIElementPerformAction((AXUIElementRef)close, kAXPressAction) == kAXErrorSuccess;
    CFTypeRef all[] = {close, window, app, system};
    for (int i = 0; i < 4; i++)
        if (all[i]) CFRelease(all[i]);
    return ok ? NULL : "no_window";
}
