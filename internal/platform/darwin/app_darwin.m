// The parts of the Mac side that need AppKit: the main loop, focus, sleep, the
// screen lock, the menu bar, notifications and the Confirm Window.

#import <AppKit/AppKit.h>
#import <ServiceManagement/ServiceManagement.h>
#import <UserNotifications/UserNotifications.h>

#include "_cgo_export.h"
#include "mac.h"

static NSString *text(const char *s) { return s ? [NSString stringWithUTF8String:s] : @""; }

static char *cstring(NSString *s) { return (char *)(s ? s.UTF8String : ""); }

static NSString *const kReminder = @"held-key";

// Which menu item was clicked. The numbers match platform.TrayItem in Go.
enum { kOpenEditor, kPause, kReload, kQuit };

@interface LBApp : NSObject <NSApplicationDelegate, UNUserNotificationCenterDelegate>
@property(strong) NSStatusItem *icon;
@property(strong) NSPanel *confirm;
@property(strong) id<NSObject> activity;
@property(strong) dispatch_semaphore_t sleepReady;
@end

static LBApp *app;

static void onMain(dispatch_block_t work) {
    if (NSThread.isMainThread) work();
    else dispatch_async(dispatch_get_main_queue(), work);
}

@implementation LBApp

- (void)start {
    // Without this, App Nap adds lag to Pad presses. It doesn't keep the Mac awake.
    self.activity = [NSProcessInfo.processInfo
        beginActivityWithOptions:NSActivityUserInitiatedAllowingIdleSystemSleep | NSActivityLatencyCritical
                          reason:@"Listening to the controller"];
    self.sleepReady = dispatch_semaphore_create(0);

    NSNotificationCenter *workspace = NSWorkspace.sharedWorkspace.notificationCenter;
    [workspace addObserver:self selector:@selector(activated:) name:NSWorkspaceDidActivateApplicationNotification object:nil];
    [workspace addObserver:self selector:@selector(willSleep:) name:NSWorkspaceWillSleepNotification object:nil];
    [workspace addObserver:self selector:@selector(didWake:) name:NSWorkspaceDidWakeNotification object:nil];

    NSDistributedNotificationCenter *system = NSDistributedNotificationCenter.defaultCenter;
    [system addObserver:self selector:@selector(locked:) name:@"com.apple.screenIsLocked" object:nil];
    [system addObserver:self selector:@selector(unlocked:) name:@"com.apple.screenIsUnlocked" object:nil];

    [self report:NSWorkspace.sharedWorkspace.frontmostApplication];
    [self watchNotifications];
}

- (void)stop {
    [NSWorkspace.sharedWorkspace.notificationCenter removeObserver:self];
    [NSDistributedNotificationCenter.defaultCenter removeObserver:self];
    if (self.icon) [NSStatusBar.systemStatusBar removeStatusItem:self.icon];
    self.icon = nil;
    if (self.activity) [NSProcessInfo.processInfo endActivity:self.activity];
    self.activity = nil;
}

// Opening Lampboard.app while it's already open means "show me the Editor".
- (BOOL)applicationShouldHandleReopen:(NSApplication *)sender hasVisibleWindows:(BOOL)visible {
    goTray(kOpenEditor);
    return NO;
}

- (void)report:(NSRunningApplication *)front {
    goFocus(cstring(front.bundleIdentifier), (int)front.processIdentifier);
}

- (void)activated:(NSNotification *)note { [self report:note.userInfo[NSWorkspaceApplicationKey]]; }

- (void)willSleep:(NSNotification *)note {
    while (dispatch_semaphore_wait(self.sleepReady, DISPATCH_TIME_NOW) == 0) {} // forget old signals
    goSleep(true);
    // macOS waits for this method to return, so held keys are let go before the Mac sleeps.
    dispatch_semaphore_wait(self.sleepReady, dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC));
}

- (void)didWake:(NSNotification *)note { goSleep(false); }
- (void)locked:(NSNotification *)note { goLock(true); }
- (void)unlocked:(NSNotification *)note { goLock(false); }

// Menu bar

- (NSMenuItem *)add:(NSString *)title tag:(NSInteger)tag enabled:(BOOL)enabled to:(NSMenu *)menu {
    NSMenuItem *item = [[NSMenuItem alloc] initWithTitle:title action:enabled ? @selector(clicked:) : NULL keyEquivalent:@""];
    item.target = self;
    item.tag = tag;
    item.enabled = enabled;
    [menu addItem:item];
    return item;
}

- (void)clicked:(NSMenuItem *)item { goTray((int)item.tag); }

- (NSImage *)pictureFor:(BOOL)halted healthy:(BOOL)healthy {
    NSColor *lit = halted ? NSColor.systemRedColor : healthy ? NSColor.systemGreenColor : NSColor.systemOrangeColor;
    return [NSImage imageWithSize:NSMakeSize(18, 18) flipped:YES drawingHandler:^BOOL(NSRect all) {
        for (int i = 0; i < 4; i++) {
            [(i == 0 ? lit : NSColor.labelColor) setFill];
            NSRect pad = NSMakeRect(1 + (i % 2) * 8.5, 1 + (i / 2) * 8.5, 7.5, 7.5);
            [[NSBezierPath bezierPathWithRoundedRect:pad xRadius:2 yRadius:2] fill];
        }
        return YES;
    }];
}

- (void)showStatus:(NSString *)status paused:(BOOL)paused halted:(BOOL)halted editor:(BOOL)editor healthy:(BOOL)healthy {
    if (!self.icon) self.icon = [NSStatusBar.systemStatusBar statusItemWithLength:NSSquareStatusItemLength];
    NSMenu *menu = [[NSMenu alloc] init];
    menu.autoenablesItems = NO;
    [self add:status tag:-1 enabled:NO to:menu];
    if (editor) [self add:@"Open Editor" tag:kOpenEditor enabled:YES to:menu];
    [self add:paused ? @"Resume" : @"Pause" tag:kPause enabled:!halted to:menu];
    [self add:@"Reload Config" tag:kReload enabled:YES to:menu];
    [menu addItem:NSMenuItem.separatorItem];
    [self add:@"Quit" tag:kQuit enabled:YES to:menu];
    self.icon.menu = menu;
    self.icon.button.image = [self pictureFor:halted healthy:healthy];
    self.icon.button.toolTip = [@"Lampboard: " stringByAppendingString:status];
}

// Confirm Window

- (void)showConfirm:(NSString *)words {
    [self hideConfirm];
    NSTextField *label = [NSTextField labelWithString:words];
    label.font = [NSFont systemFontOfSize:28 weight:NSFontWeightSemibold];
    [label sizeToFit];
    NSSize size = NSMakeSize(label.frame.size.width + 80, label.frame.size.height + 64);
    NSPanel *panel = [[NSPanel alloc] initWithContentRect:NSMakeRect(0, 0, size.width, size.height)
                                                styleMask:NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
                                                  backing:NSBackingStoreBuffered
                                                    defer:NO];
    panel.level = NSStatusWindowLevel;
    panel.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary;
    panel.releasedWhenClosed = NO;
    panel.hidesOnDeactivate = NO;
    panel.ignoresMouseEvents = YES;
    [label setFrameOrigin:NSMakePoint(40, 32)];
    [panel.contentView addSubview:label];
    [panel center];
    [panel orderFrontRegardless]; // shows it without taking keyboard focus
    self.confirm = panel;
}

- (void)hideConfirm {
    [self.confirm close];
    self.confirm = nil;
}

// Notifications

- (void)watchNotifications {
    if (!NSBundle.mainBundle.bundleIdentifier) return; // run outside the app bundle, macOS allows none
    UNUserNotificationCenter *center = UNUserNotificationCenter.currentNotificationCenter;
    center.delegate = self;
    UNNotificationAction *off = [UNNotificationAction actionWithIdentifier:@"off" title:@"Turn this off" options:0];
    [center setNotificationCategories:[NSSet setWithObject:[UNNotificationCategory categoryWithIdentifier:kReminder
                                                                                                  actions:@[ off ]
                                                                                        intentIdentifiers:@[]
                                                                                                  options:0]]];
    [self reportNotifications];
}

- (void)reportNotifications {
    [UNUserNotificationCenter.currentNotificationCenter getNotificationSettingsWithCompletionHandler:^(UNNotificationSettings *now) {
        switch (now.authorizationStatus) {
        case UNAuthorizationStatusNotDetermined: goNotifications("unknown"); break;
        case UNAuthorizationStatusDenied: goNotifications("denied"); break;
        default: goNotifications("granted"); break;
        }
    }];
}

- (void)askNotifications {
    if (!NSBundle.mainBundle.bundleIdentifier) return;
    [UNUserNotificationCenter.currentNotificationCenter
        requestAuthorizationWithOptions:UNAuthorizationOptionAlert
                      completionHandler:^(BOOL granted, NSError *error) { [self reportNotifications]; }];
}

- (void)notify:(NSString *)words button:(NSString *)button {
    if (!NSBundle.mainBundle.bundleIdentifier) return;
    UNMutableNotificationContent *content = [[UNMutableNotificationContent alloc] init];
    content.title = @"Lampboard";
    content.body = words;
    if (button.length) content.categoryIdentifier = kReminder;
    UNNotificationRequest *request = [UNNotificationRequest requestWithIdentifier:NSUUID.UUID.UUIDString content:content trigger:nil];
    [UNUserNotificationCenter.currentNotificationCenter addNotificationRequest:request withCompletionHandler:^(NSError *error) {
        if (error) goNotifyFailed();
    }];
}

- (void)userNotificationCenter:(UNUserNotificationCenter *)center
       willPresentNotification:(UNNotification *)notification
         withCompletionHandler:(void (^)(UNNotificationPresentationOptions))done {
    done(UNNotificationPresentationOptionBanner);
}

- (void)userNotificationCenter:(UNUserNotificationCenter *)center
    didReceiveNotificationResponse:(UNNotificationResponse *)response
             withCompletionHandler:(void (^)(void))done {
    BOOL reminder = [response.notification.request.content.categoryIdentifier isEqualToString:kReminder];
    if (reminder && [response.actionIdentifier isEqualToString:@"off"]) goNoticeClicked();
    else if (![response.actionIdentifier isEqualToString:UNNotificationDismissActionIdentifier]) goTray(kOpenEditor);
    done();
}

@end

void lb_run_app(void) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory]; // no Dock icon
        app = [[LBApp alloc] init];
        [NSApp setDelegate:app];
        [NSApp run];
    }
}

void lb_start(void) { onMain(^{ [app start]; }); }
void lb_stop(void) {
    if (NSThread.isMainThread) [app stop];
    else dispatch_sync(dispatch_get_main_queue(), ^{ [app stop]; });
}

void lb_notify(const char *words, const char *button) {
    NSString *w = text(words), *b = text(button);
    onMain(^{ [app notify:w button:b]; });
}
void lb_ask_notifications(void) { onMain(^{ [app askNotifications]; }); }
void lb_confirm(const char *words) {
    NSString *w = text(words);
    onMain(^{ [app showConfirm:w]; });
}
void lb_hide_confirm(void) { onMain(^{ [app hideConfirm]; }); }
void lb_tray(const char *status, bool paused, bool halted, bool editor, bool healthy) {
    NSString *s = text(status);
    onMain(^{ [app showStatus:s paused:paused halted:halted editor:editor healthy:healthy]; });
}
void lb_allow_sleep(void) {
    dispatch_semaphore_t ready = app.sleepReady;
    if (ready) dispatch_semaphore_signal(ready);
}

// Apps

static void addApps(NSMutableSet<NSString *> *ids, NSString *folder, int depth) {
    for (NSString *name in [NSFileManager.defaultManager contentsOfDirectoryAtPath:folder error:nil]) {
        NSString *path = [folder stringByAppendingPathComponent:name];
        if ([name.pathExtension isEqualToString:@"app"]) {
            NSString *bundle = [NSBundle bundleWithPath:path].bundleIdentifier;
            if (bundle) [ids addObject:bundle];
        } else if (depth > 0) {
            addApps(ids, path, depth - 1);
        }
    }
}

char *lb_app_ids(void) {
    @autoreleasepool {
        NSMutableSet<NSString *> *ids = [NSMutableSet set];
        addApps(ids, @"/Applications", 1);
        addApps(ids, @"/System/Applications", 1);
        addApps(ids, [@"~/Applications" stringByExpandingTildeInPath], 1);
        addApps(ids, @"/System/Library/CoreServices", 0); // the Finder lives here
        return strdup([ids.allObjects componentsJoinedByString:@"\n"].UTF8String);
    }
}

const char *lb_launch(const char *bundle, bool again) {
    @autoreleasepool {
        NSString *name = text(bundle);
        NSRunningApplication *open = [NSRunningApplication runningApplicationsWithBundleIdentifier:name].firstObject;
        if (!again && open && [open activateWithOptions:NSApplicationActivateAllWindows]) return NULL;
        NSURL *url = [NSWorkspace.sharedWorkspace URLForApplicationWithBundleIdentifier:name];
        if (!url) return "app_not_found";
        __block BOOL failed = NO;
        dispatch_semaphore_t done = dispatch_semaphore_create(0);
        NSWorkspaceOpenConfiguration *how = [NSWorkspaceOpenConfiguration configuration];
        how.createsNewApplicationInstance = again;
        [NSWorkspace.sharedWorkspace openApplicationAtURL:url
                                            configuration:how
                                        completionHandler:^(NSRunningApplication *started, NSError *error) {
                                            failed = error != nil;
                                            dispatch_semaphore_signal(done);
                                        }];
        dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, 10 * NSEC_PER_SEC));
        return failed ? "spawn_failed" : NULL;
    }
}

// Start at login. what is "on", "off" or "status". For "status" the answer is
// "enabled" or "disabled"; otherwise it's NULL when it worked.
const char *lb_login_item(const char *what) {
    @autoreleasepool {
        SMAppService *agent = [SMAppService agentServiceWithPlistName:@"io.github.lampboard.daemon.plist"];
        NSError *error = nil;
        if (strcmp(what, "status") == 0) return agent.status == SMAppServiceStatusEnabled ? "enabled" : "disabled";
        if (strcmp(what, "on") == 0) {
            if (agent.status == SMAppServiceStatusEnabled) return NULL;
            if ([agent registerAndReturnError:&error]) return NULL;
            return agent.status == SMAppServiceStatusRequiresApproval ? "needs_approval" : "service_failed";
        }
        if (agent.status == SMAppServiceStatusNotRegistered) return NULL;
        return [agent unregisterAndReturnError:&error] ? NULL : "service_failed";
    }
}
