// macOS 啟動回歸測試。參數是要以前景 LaunchServices 開啟的 .app 路徑。
// 使用既有的輔助使用權限讀取測試實例的視窗與選單，完全不啟動擷取。
#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>
#include <errno.h>
#include <signal.h>

static double now(void) { return NSProcessInfo.processInfo.systemUptime; }

static void tick(void) {
    [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.08]];
}

static id attr(id node, CFStringRef key) {
    if (!node) return nil;
    CFTypeRef result = NULL;
    return AXUIElementCopyAttributeValue((__bridge AXUIElementRef)node, key, &result) == kAXErrorSuccess
        ? CFBridgingRelease(result) : nil;
}

static id find(id node, NSString *role, NSString *label) {
    if ([attr(node, kAXRoleAttribute) isEqual:role] &&
        ([attr(node, kAXValueAttribute) isEqual:label] || [attr(node, kAXTitleAttribute) isEqual:label] ||
         [attr(node, kAXDescriptionAttribute) isEqual:label])) return node;
    for (id child in attr(node, kAXChildrenAttribute)) {
        id match = find(child, role, label);
        if (match) return match;
    }
    return nil;
}

static id captionWindow(id application, NSString *title) {
    for (id window in attr(application, kAXWindowsAttribute)) {
        if ([attr(window, kAXTitleAttribute) isEqual:title] &&
            ![attr(window, kAXMinimizedAttribute) boolValue]) return window;
    }
    return nil;
}

// 輔助使用介面有時仍保留隱藏視窗，另用 WindowServer 的螢幕上清單核對實際面板。
static CGWindowID visiblePanel(pid_t pid, id window) {
    CGPoint position;
    CGSize size;
    id point = attr(window, kAXPositionAttribute), extent = attr(window, kAXSizeAttribute);
    if (!point || !extent ||
        !AXValueGetValue((__bridge AXValueRef)point, kAXValueTypeCGPoint, &position) ||
        !AXValueGetValue((__bridge AXValueRef)extent, kAXValueTypeCGSize, &size)) return 0;
    NSArray *windows = CFBridgingRelease(CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly, kCGNullWindowID));
    for (NSDictionary *entry in windows) {
        if ([entry[(__bridge NSString *)kCGWindowOwnerPID] intValue] != pid ||
            [entry[(__bridge NSString *)kCGWindowLayer] intValue] != NSFloatingWindowLevel ||
            [entry[(__bridge NSString *)kCGWindowAlpha] doubleValue] <= 0) continue;
        CGRect bounds;
        if (CGRectMakeWithDictionaryRepresentation((__bridge CFDictionaryRef)entry[(__bridge NSString *)kCGWindowBounds], &bounds)
            && fabs(position.x - bounds.origin.x) < 2 && fabs(position.y - bounds.origin.y) < 2
            && fabs(size.width - bounds.size.width) < 2 && fabs(size.height - bounds.size.height) < 2)
            return [entry[(__bridge NSString *)kCGWindowNumber] unsignedIntValue];
    }
    return 0;
}

static BOOL press(id node) {
    return node && AXUIElementPerformAction((__bridge AXUIElementRef)node, kAXPressAction) == kAXErrorSuccess;
}

static BOOL exited(NSRunningApplication *app) {
    return app.terminated || (kill(app.processIdentifier, 0) == -1 && errno == ESRCH);
}

// 只讀本視窗的語言選單。用代碼後綴辨認完整版，避免系統使用不同的本地化名稱。
static NSString *menuLabel(id item) {
    for (NSString *key in @[@"AXTitle", @"AXValue", @"AXDescription"]) {
        id value = attr(item, (__bridge CFStringRef)key);
        if ([value isKindOfClass:NSString.class] && [value length]) return value;
    }
    return @"";
}

static void languageItems(id node, NSMutableArray *items) {
    if ([attr(node, kAXRoleAttribute) isEqual:@"AXMenuItem"]) {
        [items addObject:node];
        return;
    }
    for (id child in attr(node, kAXChildrenAttribute)) languageItems(child, items);
}

static BOOL checkLanguageMenu(id application, NSString *title) {
    // 清單載入完成後才有語言代碼。先確認完整選單收錄希伯來文，再回到「自動辨識」。
    double deadline = now() + 12;
    NSUInteger attempts = 0;
    while (now() < deadline && attempts < 5) {
        id panel = captionWindow(application, title);
        id popup = find(panel, @"AXPopUpButton", @"自動辨識");
        if (!popup) { tick(); continue; }
        attempts++;
        if (!press(popup)) { tick(); continue; }
        double opening = fmin(now() + 1.5, deadline);
        NSMutableArray *items = [NSMutableArray array];
        do {
            tick();
            [items removeAllObjects];
            languageItems(popup, items);
            if (items.count >= 7) break;
        } while (now() < opening);
        BOOL loaded = NO;
        id selected = nil;
        NSUInteger codes = 0;
        for (id item in items) {
            NSString *label = menuLabel(item);
            if ([label isEqual:@"自動辨識"]) selected = item;
            if ([label hasSuffix:@"(he)"]) loaded = YES;
            if ([label hasSuffix:@")"] && [label containsString:@"("]) codes++;
        }
        printf("language_items=%lu codes=%lu he=%d auto=%d first=%s\n", (unsigned long)items.count,
               (unsigned long)codes, loaded, !!selected, items.count ? menuLabel(items.firstObject).UTF8String : "");
        if (!selected) selected = find(popup, @"AXMenuItem", @"自動辨識");
        if (!selected) continue;
        AXError result = AXUIElementPerformAction((__bridge AXUIElementRef)selected, kAXPressAction);
        // 重新讀取控制項，絕不重用更新前的選單節點。
        double closing = fmin(now() + 1.5, deadline);
        do {
            tick();
            id control = find(captionWindow(application, title), @"AXPopUpButton", @"自動辨識");
            NSNumber *expanded = attr(control, kAXExpandedAttribute);
            if (!control || expanded.boolValue) continue;
            if (loaded && codes > 7 && (result == kAXErrorSuccess || result == kAXErrorCannotComplete)) {
                printf("language_menu_opened_and_closed=1 attempts=%lu ax_status=%d\n", (unsigned long)attempts, result);
                return YES;
            }
            break;
        } while (now() < closing);
        for (int i = 0; i < 5; i++) tick();
    }
    puts("FAIL async_language_menu");
    return NO;
}

static BOOL checkLaunch(NSRunningApplication *app, NSString *title) {
    pid_t pid = app.processIdentifier;
    id application = CFBridgingRelease(AXUIElementCreateApplication(pid));
    double deadline = now() + 12;
    id panel = nil;
    CGWindowID number = 0;
    while (now() < deadline && !app.terminated) {
        tick();
        panel = captionWindow(application, title);
        number = visiblePanel(pid, panel);
        if (number && app.active) break;
    }
    if (!number || !app.active) {
        printf("FAIL foreground_caption_window pid=%d active=%d alive=%d ax_window=%d onscreen_panel=%d\n",
               pid, app.active, !app.terminated, panel != nil, number != 0);
        return NO;
    }

    if (!checkLanguageMenu(application, title)) return NO;

    double start = now();
    unsigned samples = 0;
    do {
        tick();
        if (app.terminated || visiblePanel(pid, captionWindow(application, title)) != number) {
            puts("FAIL caption_window_disappeared");
            return NO;
        }
        samples++;
    } while (now() - start < 4.0);
    printf("foreground=1 async_menu=ready stable_seconds=%.3f visible_samples=%u\n", now() - start, samples);
    return YES;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        setvbuf(stdout, NULL, _IOLBF, 0);
        if (argc != 2) { fputs("usage: m1_launch APP_PATH\n", stderr); return 64; }
        if (!AXIsProcessTrusted()) { fputs("test_requires_existing_accessibility_permission\n", stderr); return 77; }
        NSURL *url = [NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]]].URLByResolvingSymlinksInPath;
        NSBundle *bundle = [NSBundle bundleWithURL:url];
        NSString *identifier = bundle.bundleIdentifier;
        if (!identifier.length) { fputs("invalid_bundle\n", stderr); return 64; }
        NSMutableSet *existing = [NSMutableSet set];
        for (NSRunningApplication *app in NSWorkspace.sharedWorkspace.runningApplications)
            [existing addObject:@(app.processIdentifier)];

        NSWorkspaceOpenConfiguration *config = NSWorkspaceOpenConfiguration.configuration;
        config.createsNewApplicationInstance = YES;
        config.activates = YES;
        __block NSRunningApplication *launched = nil;
        __block BOOL complete = NO;
        [NSWorkspace.sharedWorkspace openApplicationAtURL:url configuration:config completionHandler:
         ^(NSRunningApplication *app, NSError *error) {
            dispatch_async(dispatch_get_main_queue(), ^{
                if (error) fprintf(stderr, "LaunchServices error %ld\n", (long)error.code);
                launched = app;
                complete = YES;
            });
        }];
        double deadline = now() + 15;
        while (!complete && now() < deadline) tick();
        if (!launched || launched.processIdentifier <= 0 ||
            [existing containsObject:@(launched.processIdentifier)] || ![identifier isEqual:launched.bundleIdentifier] ||
            ![url.path isEqual:launched.bundleURL.URLByResolvingSymlinksInPath.path]) {
            fputs("did_not_confirm_new_instance\n", stderr);
            return 1;
        }
        printf("new_pid=%d\n", launched.processIdentifier);
        NSString *version = [bundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"];
        NSString *title = [NSString stringWithFormat:@"Being Bridge %@ · 即時字幕", version];
        BOOL healthy = checkLaunch(launched, title);
        AXError closeStatus = kAXErrorInvalidUIElement;
        if (healthy) {
            id app = CFBridgingRelease(AXUIElementCreateApplication(launched.processIdentifier));
            id close = attr(captionWindow(app, title), kAXCloseButtonAttribute);
            if (close) closeStatus = AXUIElementPerformAction((__bridge AXUIElementRef)close, kAXPressAction);
        }
        if (healthy) {
            deadline = now() + 5;
            while (!exited(launched) && now() < deadline) tick();
        }
        // NSApp 可能在送出 AX 回覆前已退出；先記錄紅鈕結果，再考慮清理測試程序。
        BOOL closed = (closeStatus == kAXErrorSuccess || closeStatus == kAXErrorCannotComplete) && exited(launched);
        if (!exited(launched)) {
            [launched terminate];
            deadline = now() + 6;
            while (!exited(launched) && now() < deadline) tick();
        }
        printf("close_ax_status=%d idle_red_close_quit=%d cleanup_terminated=%d\n",
               closeStatus, closed, exited(launched));
        return healthy && closed ? 0 : 1;
    }
}
