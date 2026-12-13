// 在真實 AppKit 視窗送入可重播的字幕事件，資料僅含測試句。
#define main packagedMain
#include "../src/m1/overlay.m"
#undef main

static void check(BOOL result, const char *name) {
    if (!result) { fprintf(stderr, "FAIL %s\n", name); exit(1); }
}

static void runFor(NSTimeInterval seconds) {
    [NSRunLoop.mainRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:seconds]];
}

static void checkReveal(void) {
    CaptionLine *en = [CaptionLine new], *zh = [CaptionLine new];
    [en setText:@"Meet at nine, not noon." at:10 animate:YES];
    [zh setText:@"九點見，不是中午。" at:10 animate:YES];
    check([en.visibleText isEqual:@"Meet"] && [zh.visibleText isEqual:@"九"], "first word and grapheme");
    [en advanceAt:10.055]; [zh advanceAt:10.055];
    check([en.visibleText isEqual:@"Meet at"] && [zh.visibleText isEqual:@"九點"], "second step");
    for (int i = 4; i <= 30; i++) {
        [en advanceAt:10 + i / 60.0]; [zh advanceAt:10 + i / 60.0];
    }
    [en setText:@"Meet at seven, not noon." at:11 animate:YES];
    [zh setText:@"七點見，不是中午。" at:11 animate:YES];
    check([en.visibleText isEqual:@"Meet at seven, not noon."] && [zh.visibleText isEqual:@"七點見，不是中午。"],
          "correct a read number without replaying the suffix");
    CaptionLine *mixed = [CaptionLine new];
    NSString *words = @"e\u0301cole 👨‍👩‍👧‍👦 明天 Zoom 한국어 ภาษาไทย";
    [mixed setText:words at:12 animate:YES];
    for (int i = 0; i <= 45; i++) {
        [mixed advanceAt:12 + i / 100.0];
        NSString *v = mixed.visibleText;
        check([words hasPrefix:v] && NSMaxRange([words rangeOfComposedCharacterSequenceAtIndex:v.length - 1]) == v.length,
              "every step ends at a complete Unicode grapheme");
    }
    check([mixed.visibleText isEqual:words], "mixed scripts finish");
    [mixed setText:@"一次顯示整句" at:13 animate:NO];
    check([mixed.visibleText isEqual:@"一次顯示整句"], "reduced motion");
    CaptionLine *longLine = [CaptionLine new];
    NSString *longText = [@"七點開車 " stringByPaddingToLength:180 withString:@"七點開車 " startingAtIndex:0];
    [longLine setText:longText at:14 animate:YES];
    check(longLine.visibleText.length < longText.length, "long output starts progressively");
    NSUInteger before = longLine.visibleText.length;
    [longLine advanceAt:14.41];
    check(longLine.visibleText.length == before + 1, "a delayed frame never dumps the backlog");
    for (int i = 1; i <= 175; i++) [longLine advanceAt:14.41 + i / 60.0];
    check([longLine.visibleText isEqual:longText], "long burst catches up at display cadence");
    puts("PASS progressive English, Chinese, mixed Unicode, in-place correction, reduced motion and catch-up");
}

static void event(CaptionOverlay *ui, NSInteger number, NSString *phase, NSDictionary *fields) {
    NSMutableDictionary *data = [@{@"event":@"caption", @"phase":phase, @"id":@(number)} mutableCopy];
    [data addEntriesFromDictionary:fields];
    [ui receive:data];
}

static NSString *value(NSPanel *window) { return window.contentView.accessibilityValue; }

static NSData *snapshot(NSView *view, NSRect rect) {
    NSBitmapImageRep *pixels = [view bitmapImageRepForCachingDisplayInRect:rect];
    [view cacheDisplayInRect:rect toBitmapImageRep:pixels];
    return [pixels representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
}

static NSEvent *mouse(NSEventType type, NSPanel *p, NSPoint inWindow) {
    return [NSEvent mouseEventWithType:type location:inWindow modifierFlags:0 timestamp:0
                          windowNumber:p.windowNumber context:nil eventNumber:0 clickCount:1 pressure:1];
}

// 離屏模式只替換螢幕的可用範圍。視窗、滑鼠事件及字形繪製仍走 AppKit。
@interface FixtureDisplayCaptions : DesktopCaptions
@end
@implementation FixtureDisplayCaptions
- (NSRect)visibleFrameForScreen:(NSScreen *)screen {
    (void)screen;
    return NSMakeRect(0, 0, 1440, 900);
}
@end

static void selectMode(NSSegmentedControl *mode, NSInteger segment) {
    mode.selectedSegment = segment;
    check([mode sendAction:mode.action to:mode.target], "mode control dispatches its action");
}

static void dragPanel(NSPanel *p, NSPoint start, CGFloat dx, CGFloat dy) {
    NSPoint end = [p convertPointToScreen:NSMakePoint(start.x + dx, start.y + dy)];
    [p.contentView mouseDown:mouse(NSEventTypeLeftMouseDown, p, start)];
    [p.contentView mouseDragged:mouse(NSEventTypeLeftMouseDragged, p, [p convertPointFromScreen:end])];
    [p.contentView mouseUp:mouse(NSEventTypeLeftMouseUp, p, [p convertPointFromScreen:end])];
}

static NSUInteger countInk(NSView *view) {
    NSBitmapImageRep *pixels = [view bitmapImageRepForCachingDisplayInRect:view.bounds];
    [view cacheDisplayInRect:view.bounds toBitmapImageRep:pixels];
    check(pixels.samplesPerPixel == 4 && pixels.bitsPerSample == 8, "RGBA caption bitmap");
    NSUInteger count = 0, rgba[4];
    for (NSInteger y = 0; y < pixels.pixelsHigh; y += 2) {
        for (NSInteger x = 0; x < pixels.pixelsWide; x += 2) {
            [pixels getPixel:rgba atX:x y:y];
            if (rgba[0] > 145 && rgba[3] > 145) count++;
        }
    }
    return count;
}

static void checkWorkspace(CaptionOverlay *ui, NSPanel *panel) {
    NSView *surface = [ui valueForKey:@"workspace"];
    NSButton *clear = [ui valueForKey:@"clearButton"], *start = [ui valueForKey:@"toggle"];
    NSScrollView *scroll = [ui valueForKey:@"scroll"];
    NSView *settings = [ui valueForKey:@"settingsButton"];
    NSPopover *popover = [ui valueForKey:@"preferences"];
    NSSwitch *verify = [ui valueForKey:@"verify"];
    check([settings window] == panel && [verify isDescendantOf:popover.contentViewController.view] &&
          verify.state == NSControlStateValueOn, "settings live in toolbar and default review is on");
    check(!clear.enabled && scroll.hidden && [[ui valueForKey:@"pause"] isHidden], "only relevant actions before capture");
    NSSize initial = panel.frame.size;
    NSPopUpButton *scope = [ui valueForKey:@"scope"];
    [panel setContentSize:panel.contentMinSize];
    [scope selectItemAtIndex:1]; [ui changeScope:scope];
    for (NSAppearanceName name in @[NSAppearanceNameAqua, NSAppearanceNameDarkAqua]) {
        panel.appearance = [NSAppearance appearanceNamed:name];
        [panel.contentView layoutSubtreeIfNeeded];
        NSView *picker = [ui valueForKey:@"sourcePicker"];
        NSRect pick = [picker convertRect:picker.bounds toView:surface];
        NSRect button = [start convertRect:start.bounds toView:panel.contentView];
        check(!picker.hidden && NSContainsRect(surface.bounds, pick) && NSWidth(pick) > 150 &&
              NSContainsRect(panel.contentView.bounds, button), "compact source picker and start fit in light/dark");
    }
    panel.appearance = nil;
    [scope selectItemAtIndex:0]; [ui changeScope:scope];
    [panel setFrame:NSMakeRect(NSMinX(panel.frame), NSMinY(panel.frame), initial.width, initial.height) display:YES];
    event(ui, 0, @"final", @{@"source":@"Testing.", @"traditional":@"測試。"});
    check(clear.enabled && !scroll.hidden, "first fragment replaces welcome view");
    [ui clear:nil];
    check(!clear.enabled && scroll.hidden, "clear returns to welcome view");
    puts("PASS native settings, compact layout in light and dark, transcript and idle states");
}

static void checkFramed(CaptionOverlay *ui, DesktopCaptions *desktop) {
    NSPanel *p = desktop.panel;
    NSSegmentedControl *mode = [ui valueForKey:@"desktopMode"];
    NSString *text = value(p);
    NSUInteger initialInk = countInk(p.contentView);
    check(mode.enabled && mode.selectedSegment == 0 && initialInk > 100, "start with readable click-through text");
    selectMode(mode, 1);
    check(desktop.framed && !p.ignoresMouseEvents && !p.opaque && p.level > NSFloatingWindowLevel &&
          (p.styleMask & NSWindowStyleMaskNonactivatingPanel), "interactive translucent nonactivating top panel");
    NSRect before = p.frame;
    dragPanel(p, NSMakePoint(60, 48), -12, 9);
    check(NSEqualRects(p.frame, NSOffsetRect(before, -12, 9)) && !p.ignoresMouseEvents, "frame stays movable after release");
    before = p.frame;
    dragPanel(p, NSMakePoint(NSWidth(before) - 12, 12), -NSWidth(before) / 4, 0);
    NSRect small = p.frame;
    check(fabs(NSWidth(small) - .75 * NSWidth(before)) <= 1 && fabs(NSHeight(small) - .75 * NSHeight(before)) <= 1 &&
          NSMinX(small) == NSMinX(before) && NSMaxY(small) == NSMaxY(before), "corner shrinks around the top left");
    selectMode(mode, 0);
    NSUInteger smallInk = countInk(p.contentView);
    check(p.ignoresMouseEvents && NSEqualRects(p.frame, small) && [value(p) isEqual:text] &&
          smallInk > 0 && smallInk < initialInk * .8, "switching locks position and preserves smaller painted glyphs");
    selectMode(mode, 1);
    dragPanel(p, NSMakePoint(NSWidth(small) - 12, 12), 0, -NSHeight(small) / 5);
    NSRect grown = p.frame;
    check(fabs(NSWidth(grown) - 1.2 * NSWidth(small)) <= 2 && fabs(NSHeight(grown) - 1.2 * NSHeight(small)) <= 2,
          "vertical corner drag grows both dimensions");
    DesktopCaptions *restored = [[[desktop class] alloc] init];
    CaptionLine *blank = [CaptionLine new];
    [restored displayLines:@[blank, blank, blank] previous:@[blank, blank] showOriginal:YES size:23];
    [restored showOnScreen:p.screen];
    check(restored.framed && !restored.panel.ignoresMouseEvents && NSEqualRects(restored.panel.frame, grown),
          "reopening restores mode, position and scale");
    [restored hide];
    selectMode(mode, 0);
    NSUInteger grownInk = countInk(p.contentView);
    check(grownInk > smallInk * 1.18 && [value(p) isEqual:text], "larger painted glyphs keep the same caption");
    printf("PASS frame width %.0f -> %.0f -> %.0f, bright glyph samples %lu -> %lu -> %lu\n",
           NSWidth(before), NSWidth(small), NSWidth(grown),
           (unsigned long)initialInk, (unsigned long)smallInk, (unsigned long)grownInk);
}

static void checkReading(CaptionOverlay *ui, NSPanel *p, NSString *executable) {
    NSSwitch *source = [ui valueForKey:@"showSource"], *keep = [ui valueForKey:@"keepPrevious"];
    NSSegmentedControl *variant = [ui valueForKey:@"variants"];
    source.state = NSControlStateValueOn;
    variant.selectedSegment = 0;
    [ui redraw:variant];
    event(ui, 100, @"final", @{@"source":@"Seven, not eleven.", @"traditional":@"七點，不是十一點。"});
    runFor(.055);
    NSString *shown = value(p);
    event(ui, 101, @"original", @{@"source":@"Stay here."});
    double start = NSProcessInfo.processInfo.systemUptime;
    check([value(p) isEqual:shown], "a new source cannot displace the preceding sentence before the pair is ready");
    event(ui, 102, @"original", @{@"source":@"Next sentence."});
    event(ui, 101, @"final", @{@"traditional":@"請留下，不要離開。", @"simplified":@"请留下，不要离开。"});
    event(ui, 102, @"final", @{@"traditional":@"現在七點。", @"simplified":@"现在七点。"});
    double elapsed = 0;
    do {
        check([value(p) hasPrefix:@"七點，不是十一點。"], "a queued final cannot preempt reading time");
        runFor(.025);
        elapsed = NSProcessInfo.processInfo.systemUptime - start;
    } while (elapsed < 2.91);
    runFor(.19);
    check([value(p) hasPrefix:@"請留下，不要離開。\n"] && [value(p) hasSuffix:@"現在七點。"],
          "late preceding final is presented after reading time even without another event");
    variant.selectedSegment = 1; [ui redraw:variant];
    check([value(p) hasPrefix:@"请留下，不要离开。\n"], "retained translation follows simplified selection");
    NSScrollView *scroll = [ui valueForKey:@"scroll"];
    check([[(NSTextView *)scroll.documentView string] containsString:@"现在七点。"], "history stays current");
    keep.state = NSControlStateValueOff; [ui changeReadingMode:keep];
    check(![value(p) containsString:@"请留下"] && [value(p) hasSuffix:@"现在七点。"], "compact mode removes only the preceding sentence");
    keep.state = NSControlStateValueOn; [ui changeReadingMode:keep];
    [NSUserDefaults.standardUserDefaults removeObjectForKey:@"DesktopCurrentOnly"];
    [ui clear:nil];
    variant.selectedSegment = 0; [ui redraw:variant];
    NSString *longText = [@"這是一段很長的字幕。" stringByPaddingToLength:64 withString:@"保留句尾。" startingAtIndex:0];
    event(ui, 110, @"final", @{@"traditional":longText});
    for (int n = 111; n <= 117; n++) {
        NSString *text = [NSString stringWithFormat:@"連續快講第 %d 句", n];
        event(ui, n, @"final", @{@"traditional":text});
    }
    check([[ui valueForKey:@"readUntil"] doubleValue] - NSProcessInfo.processInfo.systemUptime > 7.8 &&
          [value(p) hasPrefix:longText], "long completed cue gets eight seconds even during a burst");
    check([[ui valueForKey:@"readingQueue"] count] == 3 && [[(NSTextView *)scroll.documentView string] containsString:@"第 112 句"],
          "burst keeps the live lane current and overflow remains in history");
    [ui clear:nil];
    event(ui, 120, @"original", @{@"source":@"No more."});
    event(ui, 121, @"draft", @{@"source":@"Uncertain guess."});
    event(ui, 121, @"retracted", @{});
    event(ui, 120, @"final", @{@"traditional":@"最後一句才定稿。"});
    check([value(p) containsString:@"最後一句才定稿。"] && [ui valueForKey:@"expiry"],
          "last arriving final remains readable after a later draft was withdrawn");
    [ui clear:nil];
    variant.selectedSegment = 1; [ui redraw:variant];
    // 讓真實的 NSTask、管線與自然退出回呼跑完，子程序僅送出可重現的測試字幕。
    [ui setValue:executable forKey:@"pythonPath"];
    [ui setValue:@"--fixture-stream" forKey:@"scriptPath"];
    check([[ui valueForKey:@"sources"] isHidden] && [[ui valueForKey:@"refresh"] isHidden],
          "Mac starts with no source picker");
    [ui startWorker:NO];
    double timeout = NSProcessInfo.processInfo.systemUptime + 4;
    while ([ui valueForKey:@"worker"] && NSProcessInfo.processInfo.systemUptime < timeout) runFor(.015);
    check(![ui valueForKey:@"worker"] && [[ui valueForKey:@"status"] isKindOfClass:NSTextField.class],
          "worker exit delivered");
    while (![value(p) containsString:@"最后一句，不是九点。"] && NSProcessInfo.processInfo.systemUptime < timeout) runFor(.015);
    check([value(p) containsString:@"最后一句，不是九点。"], "last glyph appears after worker exits");
    start = NSProcessInfo.processInfo.systemUptime;
    while ([value(p) containsString:@"不是九点"] && NSProcessInfo.processInfo.systemUptime - start < 13.2) runFor(.025);
    elapsed = NSProcessInfo.processInfo.systemUptime - start;
    check(elapsed >= 11.9 && elapsed < 13.2 && ![value(p) containsString:@"九点"], "last sentence gets its full idle reading time");
    printf("PASS late translations, two concurrent sentences, reading switch, last glyph visible %.3fs at natural EOF\n", elapsed);
    [ui setValue:@"--fixture-pause" forKey:@"scriptPath"];
    [ui startWorker:NO];
    timeout = NSProcessInfo.processInfo.systemUptime + 4;
    while (![value(p) containsString:@"不是九点"] && NSProcessInfo.processInfo.systemUptime < timeout) runFor(.02);
    [ui togglePause:nil];
    while ([ui valueForKey:@"worker"] && NSProcessInfo.processInfo.systemUptime < timeout) runFor(.02);
    runFor(.2);
    check([[ui valueForKey:@"paused"] boolValue] && [value(p) containsString:@"不是九点"] && ![ui valueForKey:@"expiry"],
          "pause stops capture and keeps the received caption without an expiry timer");
    [ui togglePause:nil];
    runFor(.7);
    check(![[ui valueForKey:@"paused"] boolValue] && [ui valueForKey:@"worker"] &&
          [value(p) containsString:@"不是九点"] && [ui valueForKey:@"expiry"], "resume starts a fresh capture and restarts idle timing");
    [ui toggleCapture:nil];
    check(![value(p) containsString:@"不是九点"], "explicit stop clears captions");
    while ([ui valueForKey:@"worker"] && NSProcessInfo.processInfo.systemUptime < timeout) runFor(.02);
}

static NSTask *stallCheck(CaptionOverlay *ui) {
    [ui setValue:NSProcessInfo.processInfo.arguments.firstObject forKey:@"pythonPath"];
    [ui setValue:@"--fixture-stall/live.py" forKey:@"scriptPath"];
    [ui checkEnvironment:nil];
    [ui checkEnvironment:nil];
    NSSet *tasks = [ui valueForKey:@"startupChecks"];
    check(tasks.count == 1 && ![[ui valueForKey:@"health"] isEnabled], "only one preflight at a time");
    NSTask *task = tasks.anyObject;
    double deadline = NSProcessInfo.processInfo.systemUptime + 3;
    while (!task.running && NSProcessInfo.processInfo.systemUptime < deadline) runFor(.02);
    check(task.running, "slow preflight starts");
    return task;
}

static void checkRecovery(CaptionOverlay *ui, NSTask *stalled) {
    NSButton *health = [ui valueForKey:@"health"];
    double deadline = NSProcessInfo.processInfo.systemUptime + 3;
    while ((!health.enabled || stalled.running) && NSProcessInfo.processInfo.systemUptime < deadline) runFor(.02);
    check([health.title isEqual:@"檢查逾時"] && health.enabled && [health.toolTip containsString:@"工作碟"] &&
          !stalled.running, "timeout ends blocked check and restores retry");
    [ui setValue:@"--fixture-ready/live.py" forKey:@"scriptPath"];
    [ui checkEnvironment:nil];
    deadline = NSProcessInfo.processInfo.systemUptime + 3;
    while (!health.enabled && NSProcessInfo.processInfo.systemUptime < deadline) runFor(.02);
    check(health.enabled && [health.title isEqual:@"環境已就緒"], "retry delivers fresh result");
    NSTask *pending = stallCheck(ui);
    runFor(.12);
    check([ui applicationShouldTerminate:NSApp] == NSTerminateNow, "pending check does not hold up closing");
    deadline = NSProcessInfo.processInfo.systemUptime + 3;
    while (pending.running && NSProcessInfo.processInfo.systemUptime < deadline) runFor(.02);
    check(!pending.running && ![[ui valueForKey:@"startupChecks"] count], "no startup task survives quit");
    puts("PASS startup timeout, retry, duplicate suppression and quit cleanup");
}

int main(int argc, const char *argv[]) { @autoreleasepool {
    if (argc == 3 && !strcmp(argv[1], "-B")) {
        if (!strcmp(argv[2], "--fixture-stall/preflight.py")) {
            [NSThread sleepForTimeInterval:45];
            return 1;
        }
        if (!strcmp(argv[2], "--fixture-error/preflight.py")) return 1;
        if (!strcmp(argv[2], "--fixture-ready/preflight.py")) {
            puts("{\"ok\":true,\"details\":[\"ready\"]}");
            return 0;
        }
    }
    if (argc > 2 && (!strcmp(argv[2], "--fixture-stream") || !strcmp(argv[2], "--fixture-pause"))) {
        NSArray<NSString *> *args = NSProcessInfo.processInfo.arguments;
        if (![args containsObject:@"--system-audio"] || [args containsObject:@"--pid"] ||
            [args containsObject:@"--simultaneous"] || [args containsObject:@"--sentences"]) return 64;
        puts("{\"event\":\"caption\",\"id\":1,\"phase\":\"final\",\"source\":\"Last, not nine.\",\"traditional\":\"最後一句，不是九點。\",\"simplified\":\"最后一句，不是九点。\"}");
        fflush(stdout);
        if (!strcmp(argv[2], "--fixture-pause")) [NSThread sleepForTimeInterval:8];
        return 0;
    }
    NSApplication *app = NSApplication.sharedApplication;
    [app setActivationPolicy:NSApplicationActivationPolicyAccessory];
    if (argc == 2 && (!strcmp(argv[1], "--check-ready") || !strcmp(argv[1], "--check-failed"))) {
        NSString *fixture = !strcmp(argv[1], "--check-ready") ? @"--fixture-ready/live.py" : @"--fixture-error/live.py";
        NSString *binary = NSProcessInfo.processInfo.arguments.firstObject;
        __attribute__((objc_precise_lifetime)) CaptionOverlay *delegate =
            [[CaptionOverlay alloc] initWithArguments:@[binary, binary, fixture, @"unused"]];
        delegate.environmentCheckOnly = YES;
        app.delegate = delegate;
        [app run];
        return 0;
    }
    BOOL offscreen = argc == 2 && !strcmp(argv[1], "--offscreen");
    if (!offscreen && !NSScreen.screens.count) {
        fputs("No desktop display is available. Use --offscreen for a 1440 x 900 test surface.\n", stderr);
        return 77;
    }
    NSArray *placementKeys = @[@"DesktopCaptionOrigin", @"DesktopCaptionScale", @"DesktopCaptionFramed"];
    for (NSString *key in placementKeys) [NSUserDefaults.standardUserDefaults removeObjectForKey:key];
    checkReveal();
    CaptionOverlay *ui = [[CaptionOverlay alloc] initWithArguments:@[@"test", @"/usr/bin/false", @"/dev/null", @"/usr/bin/false"]];
    [ui applicationDidFinishLaunching:[NSNotification notificationWithName:NSApplicationDidFinishLaunchingNotification object:app]];
    NSPanel *main = [ui valueForKey:@"panel"];
    checkWorkspace(ui, main);
    double initialDeadline = NSProcessInfo.processInfo.systemUptime + 3;
    while ([[ui valueForKey:@"startupChecks"] count] && NSProcessInfo.processInfo.systemUptime < initialDeadline) runFor(.02);
    check([[[ui valueForKey:@"health"] title] isEqual:@"檢查環境"], "failed startup check is recoverable");
    NSTask *stalled = stallCheck(ui);
    DesktopCaptions *desktop = [ui valueForKey:@"desktop"];
    if (offscreen) {
        DesktopCaptions *fixture = [FixtureDisplayCaptions new];
        fixture.didPosition = desktop.didPosition;
        [ui setValue:fixture forKey:@"desktop"];
        desktop = fixture;
        puts("Offscreen AppKit display fixture: 1440 x 900");
    }
    NSPanel *p = desktop.panel;
    NSSwitch *on = [ui valueForKey:@"desktopSwitch"];
    NSButton *move = [ui valueForKey:@"moveDesktop"];
    NSSegmentedControl *variant = [ui valueForKey:@"variants"];
    NSTextView *history = [ui valueForKey:@"transcript"];
    check(!p.visible && !move.enabled, "overlay starts off");
    [(NSSwitch *)[ui valueForKey:@"keepPrevious"] setState:NSControlStateValueOn];
    on.state = NSControlStateValueOn; [ui toggleDesktop:on];
    check(p.visible && main.hidesOnDeactivate && !p.opaque && p.ignoresMouseEvents && p.level > NSFloatingWindowLevel,
          "separate transparent click-through panel");
    NSRect frame = p.frame;
    NSRect chineseSlot = NSMakeRect(0, NSHeight(p.contentView.bounds) - 92, NSWidth(p.contentView.bounds), 92);
    NSData *empty = snapshot(p.contentView, chineseSlot);
    event(ui, 1, @"draft", @{@"source":@"We meet at nine."});
    check(!history.string.length && [snapshot(p.contentView, chineseSlot) isEqual:empty],
          "a bare source cannot displace the previous pair");
    event(ui, 1, @"draft", @{@"source":@"We meet at nine.", @"traditional":@"九", @"simplified":@"九", @"partial":@YES});
    check([value(p) hasSuffix:@"\n九"] && [history.string containsString:@"\n九"],
          "show the first streamed Chinese with no sentence or stable-phrase wait");
    event(ui, 1, @"draft", @{@"source":@"We meet at nine.", @"traditional":@"九點見", @"simplified":@"九点见", @"partial":@YES});
    check([value(p) hasSuffix:@"\n九點見"], "stream continues immediately");
    event(ui, 1, @"draft", @{@"source":@"We meet at nine.", @"traditional":@"九點見。", @"simplified":@"九点见。"});
    NSString *firstPair = @"We meet at nine.\n九點見。";
    check([value(p) isEqual:firstPair] && [history.string containsString:firstPair], "first draft translation");
    NSData *unchanged = snapshot(p.contentView, chineseSlot);
    event(ui, 1, @"draft", @{@"source":@"We meet at seven."});
    event(ui, 1, @"draft", @{@"source":@"We meet at seven.", @"traditional":@"七", @"simplified":@"七", @"partial":@YES});
    check([value(p) isEqual:firstPair] && [snapshot(p.contentView, chineseSlot) isEqual:unchanged],
          "different source with a restarting stream cannot blank or replay the line");
    NSString *revised = [@"The meeting is at seven, not nine. " stringByPaddingToLength:235
                                   withString:@" We meet at seven, not nine." startingAtIndex:0];
    event(ui, 1, @"original", @{@"source":revised});
    event(ui, 1, @"translating", @{@"traditional":@"七點", @"simplified":@"七点", @"partial":@YES});
    event(ui, 1, @"draft", @{@"source":@"Stale", @"traditional":@"舊譯", @"simplified":@"旧译"});
    check([history.string containsString:firstPair] && NSEqualRects(frame, p.frame) &&
          [snapshot(p.contentView, chineseSlot) isEqual:unchanged], "no stale draft or blank between translations");
    event(ui, 1, @"final", @{@"traditional":@"七點見，不是九點。", @"simplified":@"七点见，不是九点。"});
    NSString *pair = [revised stringByAppendingString:@"\n七點見，不是九點。"];
    check([value(p) isEqual:pair] && [history.string containsString:pair], "confirmed translation replaces its own draft in place");
    NSData *before = snapshot(p.contentView, chineseSlot);
    check(![before isEqual:empty], "pixel comparison includes painted Chinese text");
    event(ui, 1, @"draft", @{@"source":@"stale"});
    event(ui, 1, @"final", @{@"source":@"stale", @"traditional":@"九點見。"});
    event(ui, 2, @"draft", @{@"source":@"Just another fragment."});
    runFor(.55);
    check([value(p) isEqual:pair] && [history.string containsString:pair] && [snapshot(p.contentView, chineseSlot) isEqual:before],
          "late edits and the next draft leave the displayed pixels unchanged");
    variant.selectedSegment = 2; [ui redraw:variant];
    check([value(p) hasSuffix:@"七點見，不是九點。\n七点见，不是九点。"], "three lanes");
    [ui moveDesktop:move];
    check(desktop.positioning && !p.ignoresMouseEvents, "move mode receives clicks");
    NSPoint was = p.frame.origin;
    [p.contentView mouseDown:mouse(NSEventTypeLeftMouseDown, p, NSMakePoint(48, 60))];
    [p.contentView mouseDragged:mouse(NSEventTypeLeftMouseDragged, p, NSMakePoint(62, 78))];
    [p.contentView mouseUp:mouse(NSEventTypeLeftMouseUp, p, NSMakePoint(48, 60))];
    check(NSEqualPoints(p.frame.origin, NSMakePoint(was.x + 14, was.y + 18)) && p.ignoresMouseEvents &&
          !desktop.positioning && [move.title isEqual:@"調整位置"], "drag and automatic click-through lock");
    checkFramed(ui, desktop);
    for (NSString *key in placementKeys) [NSUserDefaults.standardUserDefaults removeObjectForKey:key];
    event(ui, 2, @"draft", @{@"source":@"A new sentence."});
    event(ui, 1, @"review", @{@"review":@"different", @"alternate":@"old review"});
    check([value(p) containsString:@"七點見，不是九點。"] && ![value(p) containsString:@"old review"] &&
          ![history.string containsString:@"old review"], "review diagnostics never enter either caption surface");
    event(ui, 2, @"retracted", @{});
    event(ui, 2, @"final", @{@"traditional":@"不應出現"});
    check(![value(p) containsString:@"A new"] && ![value(p) containsString:@"不應出現"] &&
          [value(p) containsString:@"不是九點"], "withdrawn caption stays gone while preceding final remains");
    NSSwitch *source = [ui valueForKey:@"showSource"];
    source.state = NSControlStateValueOff; [ui redraw:source];
    event(ui, 3, @"translation_skipped", @{@"source":@"Keep this source."});
    runFor(.5);
    check([value(p) containsString:@"Keep this source."], "raw source fallback");
    [[ui valueForKey:@"expiry"] fire];
    check(![value(p) containsString:@"Keep"] && [history.string containsString:@"Keep this source."], "idle expiry only hides live text");
    [ui clear:nil];
    event(ui, 3, @"final", @{@"source":@"late"});
    check(history.string.length == 0 && ![value(p) containsString:@"late"], "clear and stale updates");
    for (int n = 4; n <= 63; n++) {
        NSString *label = [NSString stringWithFormat:@"保留測試段落 %d", n];
        event(ui, n, @"final", @{@"traditional":label, @"simplified":label});
    }
    NSScrollView *scroll = [ui valueForKey:@"scroll"];
    NSString *reading = @"保留測試段落 24";
    NSUInteger place = [history.string rangeOfString:reading].location;
    CGFloat y = [ui topOfCharacter:place] + 4;
    [scroll.contentView scrollToPoint:NSMakePoint(0, y)];
    [scroll reflectScrolledClipView:scroll.contentView];
    NSButton *jump = [ui valueForKey:@"backToLive"];
    check(!jump.hidden && [jump.title isEqual:@"回到即時"], "scroll back immediately offers a live return");
    event(ui, 7, @"final", @{@"traditional":@"修訂先前段落\n第二行\n第三行"});
    event(ui, 64, @"original", @{@"source":@"next"});
    check(![history.string containsString:@"修訂先前"] && ![history.string containsString:@"next"], "no repeat or partial in history");
    NSUInteger newPlace = [history.string rangeOfString:reading].location;
    check(newPlace != NSNotFound && fabs(scroll.contentView.bounds.origin.y - [ui topOfCharacter:newPlace] - 4) <= 1,
          "pending and duplicate events keep the reading anchor");
    history.selectedRange = NSMakeRange(newPlace, reading.length);
    [jump performClick:nil];
    runFor(.08);
    check(jump.hidden && history.selectedRange.length == 0 &&
          NSMaxY(scroll.documentVisibleRect) >= NSHeight(history.frame) - 2, "return clears selection and reaches end");
    NSString *lengthy = [@"一段很長的測試內容" stringByPaddingToLength:265 withString:@"字幕換行仍然跟隨" startingAtIndex:0];
    event(ui, 64, @"translating", @{@"source":@"obsolete", @"traditional":lengthy, @"simplified":lengthy, @"partial":@YES});
    check(![history.string containsString:lengthy], "translation for obsolete original dropped");
    event(ui, 64, @"translating", @{@"source":@"next", @"traditional":lengthy, @"simplified":lengthy, @"partial":@YES});
    runFor(.25);
    check(jump.hidden && [history.string containsString:lengthy] && NSMaxY(scroll.documentVisibleRect) >= NSHeight(history.frame) - 2,
          "return keeps following streamed translation before the final");
    event(ui, 64, @"final", @{@"traditional":lengthy});
    event(ui, 65, @"final", @{@"traditional":@"下一句即時字幕"});
    runFor(.35);
    check(jump.hidden && NSMaxY(scroll.documentVisibleRect) >= NSHeight(history.frame) - 2 &&
          [history.string containsString:@"下一句即時字幕"], "subsequent final and new sentence follow live");
    [scroll.contentView scrollToPoint:NSMakePoint(0, 30)];
    check(!jump.hidden, "second scroll enters history");
    event(ui, 67, @"final", @{@"traditional":@"新結尾", @"simplified":@"新结尾"});
    NSString *live = [value(p) copy];
    event(ui, 66, @"final", @{@"traditional":@"補到的前句", @"simplified":@"补到的前句"});
    check([value(p) isEqual:live] && !jump.hidden &&
          [history.string rangeOfString:@"補到的前句"].location < [history.string rangeOfString:@"新結尾"].location,
          "a late prior final is inserted before the new sentence without a live rewind");
    [jump performClick:nil]; runFor(.08);
    event(ui, 68, @"original", @{@"source":@"pending before clear"});
    [ui clear:nil];
    event(ui, 68, @"final", @{@"traditional":@"不應重現"});
    check(!history.string.length, "clear also discards pending cues");
    for (int n = 69; n < 90; ++n) {
        NSString *text = [NSString stringWithFormat:@"測試 %d", n];
        event(ui, n, @"final", @{@"traditional":text, @"simplified":text});
    }
    [scroll.contentView scrollToPoint:NSMakePoint(0, 30)];
    [scroll.contentView scrollToPoint:NSMakePoint(0, NSHeight(history.frame) - NSHeight(scroll.contentView.bounds))];
    check(jump.hidden, "scrolling back down also resumes automatic following");
    history.selectedRange = NSMakeRange(4,2);
    check(!jump.hidden, "selection pauses follow and offers return");
    [ui clear:nil];
    event(ui, 91, @"final", @{@"source":@"Seven.", @"traditional":@"七點。"});
    event(ui, 91, @"review", @{@"review":@"different", @"alternate":@"Eleven.", @"message":@"請核對數字表記"});
    runFor(.35);
    check(![value(p) containsString:@"請核對"] && ![history.string containsString:@"請核對"] &&
          ![history.string containsString:@"Eleven."] && [history.string containsString:@"七點。"],
          "no reading task or alternate transcript in history or desktop");
    [ui clear:nil];
    check(jump.hidden, "clear resets live state");
    puts("PASS native scroll-back, anchor, return button, wrapping, selection and automatic following");
    source.state = NSControlStateValueOn;
    variant.selectedSegment = 2; [ui redraw:variant];
    NSDictionary *start = @{@"source":@"We have enough time", @"traditional":@"我們有足夠的時間", @"simplified":@"我们有足够的时间"};
    event(ui, 92, @"progress", start);
    NSString *first = [value(p) copy];
    check([first isEqual:@"We have enough time\n我們有足夠的時間\n我们有足够的时间"] &&
          [history.string containsString:first], "first phrase appears before any original or final");
    NSRect phraseFrame = p.frame;
    NSData *painted = snapshot(p.contentView, p.contentView.bounds);
    event(ui, 92, @"progress", @{@"source":@"We have enough time to go", @"traditional":@"時間足夠", @"simplified":@"时间足够"});
    event(ui, 92, @"draft", @{@"source":@"Do not display."});
    check([value(p) isEqual:first] && [snapshot(p.contentView, p.contentView.bounds) isEqual:painted],
          "incompatible progress cannot repaint visible pixels");
    NSDictionary *next = @{@"source":@"We have enough time to finish", @"traditional":@"我們有足夠的時間完成",
                            @"simplified":@"我们有足够的时间完成"};
    event(ui, 92, @"progress", next);
    NSString *longer = [value(p) copy];
    check([longer containsString:@"我們有足夠的時間完成"] && [history.string containsString:longer] &&
          NSEqualRects(phraseFrame,p.frame) && [[ui valueForKey:@"order"] count] == 1,
          "append in both views without adding a new cue or moving the panel");
    event(ui, 92, @"progress", start);
    event(ui, 92, @"original", @{@"source":@"We have enough time to finish it."});
    event(ui, 92, @"progress", @{@"source":@"We have enough time to finish late", @"traditional":@"我們有足夠的時間完成錯誤",
                                 @"simplified":@"我们有足够的时间完成错误"});
    check([value(p) isEqual:longer] && [history.string containsString:longer], "original confirmation cannot blank the prefix");
    event(ui, 92, @"final", @{@"traditional":@"我們有足夠的時間完成它。", @"simplified":@"我们有足够的时间完成它。"});
    event(ui, 92, @"progress", start);
    check([value(p) containsString:@"我們有足夠的時間完成它。"] && [history.string containsString:value(p)] &&
          [[ui valueForKey:@"order"] count] == 1, "single final survives late progress");
    event(ui, 93, @"progress", start);
    event(ui, 93, @"final", @{@"source":@"Time ran out.", @"traditional":@"時間到了。", @"simplified":@"时间到了。"});
    check([value(p) hasSuffix:@"時間到了。\n时间到了。"] && [history.string containsString:@"時間到了。"],
          "a genuine correction commits once with both scripts");
    event(ui, 94, @"progress", start);
    event(ui, 94, @"retracted", @{});
    event(ui, 94, @"progress", start);
    check(![history.string containsString:@"We have enough time\n"], "withdrawn preview does not return");
    [ui clear:nil];
    puts("PASS simultaneous paired preview, extension, pixels, correction, cancellation and no stale repaint");
    checkReading(ui, p, NSProcessInfo.processInfo.arguments.firstObject);
    on.state = NSControlStateValueOff; [ui toggleDesktop:on];
    check(!p.visible && !main.hidesOnDeactivate, "toggle off restores controls");
    checkRecovery(ui, stalled);
    puts("PASS immediate streaming, in-place revision, stable glyphs, variants, dragging, expiry and lifecycle");
} return 0; }
