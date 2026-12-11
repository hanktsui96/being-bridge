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
    NSButton *source = [ui valueForKey:@"showSource"], *keep = [ui valueForKey:@"keepPrevious"];
    NSSegmentedControl *variant = [ui valueForKey:@"variants"];
    source.state = NSControlStateValueOn;
    variant.selectedSegment = 0;
    [ui redraw:variant];
    event(ui, 100, @"final", @{@"source":@"Seven, not eleven.", @"traditional":@"七點，不是十一點。"});
    runFor(.055);
    event(ui, 101, @"original", @{@"source":@"Stay here."});
    double start = NSProcessInfo.processInfo.systemUptime;
    check([value(p) hasPrefix:@"七點，不是十一點。\nStay"], "a new source after 55ms preserves the complete preceding ending");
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

int main(int argc, const char *argv[]) { @autoreleasepool {
    if (argc > 2 && (!strcmp(argv[2], "--fixture-stream") || !strcmp(argv[2], "--fixture-pause"))) {
        NSArray<NSString *> *args = NSProcessInfo.processInfo.arguments;
        if (![args containsObject:@"--system-audio"] || [args containsObject:@"--pid"]) return 64;
        puts("{\"event\":\"caption\",\"id\":1,\"phase\":\"final\",\"source\":\"Last, not nine.\",\"traditional\":\"最後一句，不是九點。\",\"simplified\":\"最后一句，不是九点。\"}");
        fflush(stdout);
        if (!strcmp(argv[2], "--fixture-pause")) [NSThread sleepForTimeInterval:8];
        return 0;
    }
    NSApplication *app = NSApplication.sharedApplication;
    [app setActivationPolicy:NSApplicationActivationPolicyAccessory];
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
    DesktopCaptions *desktop = [ui valueForKey:@"desktop"];
    if (offscreen) {
        DesktopCaptions *fixture = [FixtureDisplayCaptions new];
        fixture.didPosition = desktop.didPosition;
        [ui setValue:fixture forKey:@"desktop"];
        desktop = fixture;
        puts("Offscreen AppKit display fixture: 1440 x 900");
    }
    NSPanel *p = desktop.panel;
    NSButton *on = [ui valueForKey:@"desktopSwitch"], *move = [ui valueForKey:@"moveDesktop"];
    NSSegmentedControl *variant = [ui valueForKey:@"variants"];
    NSTextView *history = [ui valueForKey:@"transcript"];
    check(!p.visible && !move.enabled, "overlay starts off");
    [(NSButton *)[ui valueForKey:@"keepPrevious"] setState:NSControlStateValueOn];
    on.state = NSControlStateValueOn; [ui toggleDesktop:on];
    check(p.visible && main.hidesOnDeactivate && !p.opaque && p.ignoresMouseEvents && p.level > NSFloatingWindowLevel,
          "separate transparent click-through panel");
    NSRect frame = p.frame;
    NSRect chineseSlot = NSMakeRect(0, NSHeight(p.contentView.bounds) - 92, NSWidth(p.contentView.bounds), 92);
    NSData *empty = snapshot(p.contentView, chineseSlot);
    event(ui, 1, @"draft", @{@"source":@"We meet at nine.", @"traditional":@"九點見。", @"simplified":@"九点见。"});
    if (!NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion)
        check([value(p) isEqual:@"We\n九"] && [history.string containsString:@"We\n九"], "first UI frame in both views");
    runFor(.55);
    check([value(p) isEqual:@"We meet at nine.\n九點見。"], "draft fully readable");
    NSData *before = snapshot(p.contentView, chineseSlot);
    check(![before isEqual:empty], "pixel comparison includes painted Chinese text");
    NSString *revised = [@"The meeting is at seven, not nine. " stringByPaddingToLength:235
                                   withString:@" We meet at seven, not nine." startingAtIndex:0];
    event(ui, 1, @"original", @{@"source":revised});
    runFor(.55);
    check(![value(p) containsString:@"九點見。"] && [value(p) containsString:@"暫譯修訂中"] &&
          ![history.string containsString:@"九點見。"] && NSEqualPoints(frame.origin, p.frame.origin),
          "source correction immediately retracts old time, with a revision notice");
    event(ui, 1, @"translating", @{@"traditional":@"七點", @"simplified":@"七点", @"partial":@YES});
    check(![value(p) containsString:@"九點見。"] && [history.string containsString:@"暫譯"], "no stale number during retranslation");
    event(ui, 1, @"final", @{@"traditional":@"七點見，不是九點。", @"simplified":@"七点见，不是九点。"});
    runFor(.55);
    check([value(p) hasSuffix:@"七點見，不是九點。"] && [history.string containsString:revised], "correct final and full history");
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
          [history.string containsString:@"old review"], "late review only updates history");
    event(ui, 2, @"retracted", @{});
    event(ui, 2, @"final", @{@"traditional":@"不應出現"});
    check(![value(p) containsString:@"A new"] && ![value(p) containsString:@"不應出現"] &&
          [value(p) containsString:@"不是九點"], "withdrawn caption stays gone while preceding final remains");
    NSButton *source = [ui valueForKey:@"showSource"];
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
    event(ui, 7, @"review", @{@"review":@"different", @"alternate":@"A correction to an earlier cue."});
    event(ui, 64, @"original", @{@"source":@"next"});
    NSUInteger newPlace = [history.string rangeOfString:reading].location;
    check(newPlace != NSNotFound && fabs(scroll.contentView.bounds.origin.y - [ui topOfCharacter:newPlace] - 4) <= 1,
          "history reading anchor survives an earlier review and oldest cue eviction");
    [ui clear:nil];
    event(ui, 70, @"final", @{@"source":@"Seven.", @"traditional":@"七點。"});
    event(ui, 70, @"review", @{@"review":@"different", @"alternate":@"Eleven.", @"message":@"請核對數字表記"});
    check([value(p) containsString:@"請核對數字表記"] && ![value(p) containsString:@"Eleven."],
          "review notice on desktop without replacing primary translation");
    [ui clear:nil];
    check(![value(p) containsString:@"請核對"], "clear review notice");
    checkReading(ui, p, NSProcessInfo.processInfo.arguments.firstObject);
    on.state = NSControlStateValueOff; [ui toggleDesktop:on];
    check(!p.visible && !main.hidesOnDeactivate, "toggle off restores controls");
    puts("PASS native progressive display, fixed glyph position, retranslation, variants, dragging, expiry and lifecycle");
} return 0; }
