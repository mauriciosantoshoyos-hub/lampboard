// Media keys, such as Play. They're system events that only NSEvent can make.

#import <AppKit/AppKit.h>

#include "mac.h"

void lb_media_key(int key) {
    @autoreleasepool {
        for (int state = 0xA; state <= 0xB; state++) { // 0xA is down, 0xB is up
            NSEvent *event = [NSEvent otherEventWithType:NSEventTypeSystemDefined
                                                location:NSZeroPoint
                                           modifierFlags:(NSEventModifierFlags)(state << 8)
                                               timestamp:0
                                            windowNumber:0
                                                 context:nil
                                                 subtype:8
                                                   data1:(key << 16) | (state << 8)
                                                   data2:-1];
            CGEventPost(kCGHIDEventTap, event.CGEvent);
        }
    }
}
