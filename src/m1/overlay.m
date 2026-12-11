// AppKit 浮動字幕視窗。腳本與探針的絕對路徑由啟動器傳入。
#import <Cocoa/Cocoa.h>
#import "DesktopCaptions.h"
#import "DeckDisplay.h"

static NSString *stringField(NSDictionary *object, NSString *key) {
    return [object[key] isKindOfClass:NSString.class] ? object[key] : @"";
}

static BOOL sourceFallback(NSDictionary *entry) {
    NSString *phase = entry[@"phase"];
    return [phase isEqual:@"translation_error"] || [phase isEqual:@"translation_skipped"];
}

static NSString *readingText(NSDictionary *entry) {
    if (sourceFallback(entry)) return stringField(entry, @"source");
    NSString *text = stringField(entry, @"traditional");
    return text.length ? text : stringField(entry, @"simplified");
}

static NSButton *button(NSString *title, id target, SEL action) {
    return [NSButton buttonWithTitle:title target:target action:action];
}

static NSStackView *row(NSArray<NSView *> *views) {
    NSStackView *stack = [NSStackView stackViewWithViews:views];
    stack.orientation = NSUserInterfaceLayoutOrientationHorizontal;
    stack.alignment = NSLayoutAttributeCenterY;
    stack.spacing = 8;
    return stack;
}

static void addOption(NSPopUpButton *menu, NSString *title, NSString *code) {
    [menu addItemWithTitle:title];
    menu.lastItem.representedObject = code;
}

@interface CaptionOverlay : NSObject <NSApplicationDelegate, NSWindowDelegate> {
    NSString *pythonPath, *scriptPath, *probePath, *deckConnector;
    NSPopUpButton *device, *scope;
    DeckDisplay *deckDisplay;
    NSUInteger sourceRequest;
    NSPanel *panel;
    NSComboBox *sources;
    NSDictionary<NSString *, NSNumber *> *sourcePIDs;
    NSPopUpButton *language, *recognizer;
    NSButton *refresh, *toggle, *pause, *verify, *showSource, *muteSource;
    NSButton *desktopSwitch, *moveDesktop, *keepPrevious;
    NSSegmentedControl *desktopMode;
    DesktopCaptions *desktop;
    NSString *currentCue;
    unsigned long long newestCue;
    NSDictionary<NSString *, CaptionLine *> *lines;
    CaptionLine *blank;
    NSTimer *animation, *expiry;
    BOOL desktopExpired;
    NSString *previousCandidate, *readingCue, *readingContent;
    NSMutableArray<NSString *> *readingQueue;
    NSArray<CaptionLine *> *previousLines;
    NSTimer *readingTimer;
    NSTimeInterval readUntil;
    NSArray<NSString *> *historyKeys;
    NSMutableDictionary<NSString *, NSAttributedString *> *historyBlocks;
    NSDictionary *languageCodes;
    NSSegmentedControl *variants;
    NSScrollView *scroll;
    NSTextView *transcript;
    NSTextField *status;
    NSButton *namesButton, *health;
    NSPopUpButton *presets;
    NSTask *worker;
    NSMutableArray<NSString *> *order;
    NSMutableDictionary<NSString *, NSMutableDictionary *> *captions;
    NSMutableOrderedSet<NSString *> *discarded;
    CGFloat fontSize;
    BOOL stopping, quitting, refreshing, paused, pauseRequested, workerReportedError;
    unsigned long long generation, clearedThrough;
}
- (instancetype)initWithArguments:(NSArray<NSString *> *)args;
@end

@implementation CaptionOverlay
- (instancetype)initWithArguments:(NSArray<NSString *> *)args {
    if ((self = [super init])) {
        pythonPath = args[1]; scriptPath = args[2]; probePath = args[3];
        order = [NSMutableArray new];
        captions = [NSMutableDictionary new];
        discarded = [NSMutableOrderedSet new];
        historyBlocks = [NSMutableDictionary new];
        blank = [CaptionLine new];
        readingQueue = [NSMutableArray new];
        previousLines = @[[CaptionLine new], [CaptionLine new]];
        fontSize = 23;
    }
    return self;
}

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    (void)notification;
    NSMenu *bar = [NSMenu new];
    NSMenuItem *appItem = [bar addItemWithTitle:@"Being Bridge" action:NULL keyEquivalent:@""];
    appItem.submenu = [[NSMenu alloc] initWithTitle:@"Being Bridge"];
    [appItem.submenu addItemWithTitle:@"結束 Being Bridge" action:@selector(terminate:) keyEquivalent:@"q"];
    NSMenuItem *edit = [bar addItemWithTitle:@"編輯" action:NULL keyEquivalent:@""];
    edit.submenu = [[NSMenu alloc] initWithTitle:@"編輯"];
    [edit.submenu addItemWithTitle:@"剪下" action:@selector(cut:) keyEquivalent:@"x"];
    [edit.submenu addItemWithTitle:@"複製" action:@selector(copy:) keyEquivalent:@"c"];
    [edit.submenu addItemWithTitle:@"貼上" action:@selector(paste:) keyEquivalent:@"v"];
    [edit.submenu addItemWithTitle:@"全選" action:@selector(selectAll:) keyEquivalent:@"a"];
    NSApp.mainMenu = bar;
    panel = [[NSPanel alloc] initWithContentRect:NSMakeRect(0, 0, 840, 360)
                                      styleMask:(NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                                                 NSWindowStyleMaskResizable | NSWindowStyleMaskMiniaturizable)
                                        backing:NSBackingStoreBuffered defer:NO];
    NSString *version = [NSBundle.mainBundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"];
    panel.title = version.length ? [NSString stringWithFormat:@"Being Bridge %@ · 即時字幕", version]
                                 : @"Being Bridge · 即時字幕";
    panel.level = NSFloatingWindowLevel;
    panel.hidesOnDeactivate = NO;
    panel.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary;
    panel.minSize = NSMakeSize(760, 270);
    panel.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
    panel.delegate = self;
    sources = [NSComboBox new];
    sources.toolTip = @"只擷取清單中選定的播放來源。";
    sources.completes = YES;
    sources.numberOfVisibleItems = 12;
    [sources setContentHuggingPriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];
    refresh = button(@"更新來源", self, @selector(refreshSources:));
    toggle = button(@"開始", self, @selector(toggleCapture:));
    pause = button(@"暫停", self, @selector(togglePause:));
    pause.enabled = NO;
    pause.toolTip = @"暫停收音並留住已收到的字幕，繼續後從當下收音。";
    toggle.bezelColor = NSColor.controlAccentColor;
    NSString *config = NSProcessInfo.processInfo.environment[@"BEING_BRIDGE_DECK_CONFIG"];
    deckConnector = [NSBundle.mainBundle pathForResource:@"deck-connect" ofType:nil];
    if (config.length && deckConnector && [NSFileManager.defaultManager isReadableFileAtPath:config]) {
        device = [NSPopUpButton new];
        [device addItemsWithTitles:@[@"這台 Mac", @"Steam Deck"]];
        device.toolTip = @"選擇播放裝置。Deck 的聲音經區網傳到這台 Mac 翻譯。";
        device.target = self;
        device.action = @selector(changeDevice:);
        deckDisplay = [DeckDisplay new];
    }
    NSMutableArray *sourceControls = [NSMutableArray array];
    if (device) [sourceControls addObject:device];
    scope = [NSPopUpButton new];
    [scope addItemsWithTitles:@[@"全機聲音", @"單一程式"]];
    scope.toolTip = @"全機包含同時播放的其他聲音。單一程式可只聽指定播放器。";
    scope.target = self;
    scope.action = @selector(changeScope:);
    [sourceControls addObjectsFromArray:@[scope, sources, refresh, [NSView new], pause, toggle]];
    NSStackView *top = row(sourceControls);

    language = [NSPopUpButton new];
    for (NSArray *option in @[@[@"自動辨識", @"auto"], @[@"英語", @"en"], @[@"粵語", @"yue"],
                               @[@"普通話", @"zh"], @[@"日語", @"ja"], @[@"韓語", @"ko"], @[@"泰語", @"th"]])
        addOption(language, option[0], option[1]);
    language.toolTip = @"自動辨識或鎖定來源語言";
    recognizer = [NSPopUpButton new];
    addOption(recognizer, @"自動選模型", @"auto");
    addOption(recognizer, @"Qwen", @"qwen");
    addOption(recognizer, @"Whisper", @"whisper");
    recognizer.target = self;
    recognizer.action = @selector(updateLanguages:);
    recognizer.toolTip = @"本機語音辨識模型";
    verify = [NSButton checkboxWithTitle:@"雙模型複核" target:nil action:NULL];
    verify.toolTip = @"比對兩份辨識，數字、否定和專名有差異時在桌面提示。";
    verify.state = NSControlStateValueOn;
    showSource = [NSButton checkboxWithTitle:@"顯示原文" target:self action:@selector(redraw:)];
    showSource.state = NSControlStateValueOn;
    muteSource = [NSButton checkboxWithTitle:@"靜音原聲" target:nil action:NULL];
    muteSource.toolTip = @"開啟時，擷取期間會靜音 Mac 的播放聲音，字幕繼續更新。";
    keepPrevious = [NSButton checkboxWithTitle:@"保留上句" target:self action:@selector(changeReadingMode:)];
    keepPrevious.state = ![NSUserDefaults.standardUserDefaults boolForKey:@"DesktopCurrentOnly"];
    keepPrevious.toolTip = @"桌面字幕上方保留前句中文，下方繼續顯示當句。";
    NSStackView *options = row(@[language, recognizer, verify, showSource, muteSource, keepPrevious]);

    scroll = [NSScrollView new];
    scroll.hasVerticalScroller = YES;
    scroll.autohidesScrollers = YES;
    scroll.drawsBackground = NO;
    transcript = [[NSTextView alloc] initWithFrame:NSMakeRect(0, 0, 700, 100)];
    transcript.editable = NO;
    transcript.selectable = YES;
    transcript.drawsBackground = NO;
    transcript.verticallyResizable = YES;
    transcript.horizontallyResizable = NO;
    transcript.textContainer.widthTracksTextView = YES;
    transcript.textContainer.containerSize = NSMakeSize(700, CGFLOAT_MAX);
    transcript.autoresizingMask = NSViewWidthSizable;
    transcript.textContainerInset = NSMakeSize(3, 5);
    scroll.documentView = transcript;
    status = [NSTextField labelWithString:@""];
    status.lineBreakMode = NSLineBreakByTruncatingTail;
    status.textColor = NSColor.secondaryLabelColor;
    [status setContentCompressionResistancePriority:200 forOrientation:NSLayoutConstraintOrientationHorizontal];
    variants = [NSSegmentedControl segmentedControlWithLabels:@[@"繁體", @"簡體", @"繁＋簡"]
                                                 trackingMode:NSSegmentSwitchTrackingSelectOne
                                                       target:self action:@selector(redraw:)];
    variants.selectedSegment = 0;
    NSButton *small = button(@"字−", self, @selector(changeSize:));
    NSButton *large = button(@"字＋", self, @selector(changeSize:));
    small.tag = -1; large.tag = 1;
    desktop = [DesktopCaptions new];
    desktopSwitch = [NSButton checkboxWithTitle:@"桌面字幕" target:self action:@selector(toggleDesktop:)];
    desktopSwitch.toolTip = @"在其他視窗上方顯示字幕。";
    desktopMode = [NSSegmentedControl segmentedControlWithLabels:@[@"滑鼠穿透", @"透明字幕框"]
        trackingMode:NSSegmentSwitchTrackingSelectOne target:self action:@selector(changeDesktopMode:)];
    desktopMode.accessibilityLabel = @"桌面字幕模式";
    [desktopMode setToolTip:@"直接點擊字幕下方的影片。" forSegment:0];
    [desktopMode setToolTip:@"拖曳框內移動，拉右下角可連同文字一起縮放。" forSegment:1];
    moveDesktop = button(@"調整位置", self, @selector(moveDesktop:));
    [self updateDesktopControls];
    __weak NSButton *moveButton = moveDesktop;
    desktop.didPosition = ^{ moveButton.title = @"調整位置"; };
    NSView *spacer = [NSView new];
    namesButton = button(@"專名詞庫…", self, @selector(editNames:));
    namesButton.toolTip = @"人名與品牌只在本機保存，供 Qwen 辨識參考。";
    health = button(@"檢查環境", self, @selector(checkEnvironment:));
    presets = [[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:YES];
    [presets addItemsWithTitles:@[@"字幕樣式", @"電影 · 中文雙句", @"遊戲 · 精簡單句", @"會議 · 雙語對照"]];
    presets.target = self;
    presets.action = @selector(applyPreset:);
    NSStackView *info = row(@[status, [NSView new], health, namesButton, presets]);
    NSStackView *bottom = row(@[desktopSwitch, desktopMode, moveDesktop, spacer, variants, small, large,
                                button(@"清除", self, @selector(clear:))]);

    NSView *content = panel.contentView;
    for (NSView *view in @[top, options, scroll, info, bottom]) {
        view.translatesAutoresizingMaskIntoConstraints = NO;
        [content addSubview:view];
        [view.leadingAnchor constraintEqualToAnchor:content.leadingAnchor constant:14].active = YES;
        [view.trailingAnchor constraintEqualToAnchor:content.trailingAnchor constant:-14].active = YES;
    }
    [NSLayoutConstraint activateConstraints:@[
        [top.topAnchor constraintEqualToAnchor:content.topAnchor constant:10],
        [sources.widthAnchor constraintGreaterThanOrEqualToConstant:180],
        [options.topAnchor constraintEqualToAnchor:top.bottomAnchor constant:6],
        [scroll.topAnchor constraintEqualToAnchor:options.bottomAnchor constant:8],
        [info.topAnchor constraintEqualToAnchor:scroll.bottomAnchor constant:4],
        [bottom.topAnchor constraintEqualToAnchor:info.bottomAnchor constant:4],
        [bottom.bottomAnchor constraintEqualToAnchor:content.bottomAnchor constant:-10],
    ]];
    [self changeScope:nil];
    [panel center];
    [panel makeKeyAndOrderFront:nil];
    [NSApp activate];
    [self loadLanguageCodes];
    [self checkEnvironment:nil];
}

- (void)checkEnvironment:(id)sender {
    health.enabled = NO;
    health.title = @"檢查中…";
    BOOL showReport = sender != nil;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        NSTask *check = [NSTask new];
        check.executableURL = [NSURL fileURLWithPath:self->pythonPath];
        NSString *script = [self->scriptPath.stringByDeletingLastPathComponent stringByAppendingPathComponent:@"preflight.py"];
        check.arguments = @[@"-B", script];
        NSPipe *pipe = [NSPipe pipe];
        check.standardOutput = pipe;
        check.standardError = NSFileHandle.fileHandleWithNullDevice;
        NSDictionary *report = nil;
        if ([check launchAndReturnError:nil]) {
            NSData *data = [pipe.fileHandleForReading readDataToEndOfFile];
            [check waitUntilExit];
            if (!check.terminationStatus && data.length)
                report = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        }
        NSArray *details = report[@"details"] ?: @[@"請確認工作碟、本機 Python 和模型環境。"];
        NSString *body = [[details componentsJoinedByString:@"\n"] stringByAppendingString:
            @"\n\n只檢查檔案與本機服務。按「開始」時才會嘗試擷取和確認系統授權。"];
        dispatch_async(dispatch_get_main_queue(), ^{
            self->health.title = [report[@"ok"] boolValue] ? @"環境已就緒" : @"檢查環境 ⚠";
            self->health.toolTip = body;
            self->health.enabled = YES;
            if (!showReport || self->quitting) return;
            NSAlert *alert = [NSAlert new];
            alert.messageText = @"本機環境檢查";
            alert.informativeText = body;
            [alert addButtonWithTitle:@"完成"];
            [alert addButtonWithTitle:@"重新檢查"];
            [alert beginSheetModalForWindow:self->panel completionHandler:^(NSModalResponse result) {
                if (result == NSAlertSecondButtonReturn) [self checkEnvironment:self->health];
            }];
        });
    });
}

- (void)editNames:(id)sender {
    (void)sender;
    NSAlert *alert = [NSAlert new];
    alert.messageText = @"專名詞庫";
    alert.informativeText = @"用逗號分隔人名、產品或品牌，最多 32 個，每個 48 字以內。只儲存在這台 Mac，供 Qwen 辨識參考。清空後儲存即可移除。";
    NSTextField *field = [[NSTextField alloc] initWithFrame:NSMakeRect(0, 0, 425, 26)];
    field.placeholderString = @"例如　Zoom、OpenAI、Steam Deck";
    field.stringValue = [NSUserDefaults.standardUserDefaults stringForKey:@"CaptionVocabulary"] ?: @"";
    field.usesSingleLineMode = YES;
    alert.accessoryView = field;
    [alert addButtonWithTitle:@"儲存"];
    [alert addButtonWithTitle:@"取消"];
    alert.window.initialFirstResponder = field;
    [alert beginSheetModalForWindow:panel completionHandler:^(NSModalResponse result) {
        if (result != NSAlertFirstButtonReturn) return;
        NSMutableOrderedSet *names = [NSMutableOrderedSet new];
        NSCharacterSet *separators = [NSCharacterSet characterSetWithCharactersInString:@",，、;；\r\n"];
        for (NSString *item in [field.stringValue componentsSeparatedByCharactersInSet:separators]) {
            NSString *name = [item stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
            if (!name.length) continue;
            if (name.length > 48 || [name rangeOfCharacterFromSet:
                    [NSCharacterSet characterSetWithCharactersInString:@"<>|"]].location != NSNotFound) {
                self->status.stringValue = @"未儲存，請將每個詞縮至 48 字以內，並移除 < > | 符號。";
                return;
            }
            [names addObject:name];
        }
        if (names.count > 32) {
            self->status.stringValue = @"未儲存，專名最多 32 個。";
            return;
        }
        if (names.count)
            [NSUserDefaults.standardUserDefaults setObject:[names.array componentsJoinedByString:@"，"] forKey:@"CaptionVocabulary"];
        else [NSUserDefaults.standardUserDefaults removeObjectForKey:@"CaptionVocabulary"];
        self->status.stringValue = names.count ? [NSString stringWithFormat:@"已儲存 %lu 個專名，下次開始時生效。",
            (unsigned long)names.count] : @"已清空專名詞庫";
    }];
}

- (void)applyPreset:(NSPopUpButton *)sender {
    NSInteger style = sender.indexOfSelectedItem;
    if (style < 1 || style > 3) return;
    showSource.state = style == 3 ? NSControlStateValueOn : NSControlStateValueOff;
    keepPrevious.state = style == 2 ? NSControlStateValueOff : NSControlStateValueOn;
    fontSize = style == 1 ? 27 : (style == 2 ? 21 : 23);
    [self changeReadingMode:sender];
    [self redraw:sender];
}

- (void)loadLanguageCodes {
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSTask *task = [NSTask new];
        task.executableURL = [NSURL fileURLWithPath:self->pythonPath];
        task.currentDirectoryURL = [NSURL fileURLWithPath:self->scriptPath.stringByDeletingLastPathComponent];
        task.arguments = @[@"-B", @"-c", @"import json; from asr import QWEN_LANGUAGES as q, WHISPER_LANGUAGES as w; print(json.dumps({'auto':sorted(set(q)|set(w)),'qwen':sorted(q),'whisper':sorted(w)}))"];
        task.standardError = [NSFileHandle fileHandleWithNullDevice];
        NSPipe *pipe = [NSPipe pipe];
        task.standardOutput = pipe;
        if (![task launchAndReturnError:nil]) return;
        NSData *data = [pipe.fileHandleForReading readDataToEndOfFile];
        [task waitUntilExit];
        NSDictionary *codes = data.length ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        if (task.terminationStatus || ![codes isKindOfClass:NSDictionary.class]) return;
        dispatch_async(dispatch_get_main_queue(), ^{
            self->languageCodes = codes;
            [self updateLanguages:nil];
        });
    });
}

- (void)updateLanguages:(id)sender {
    (void)sender;
    NSArray *codes = languageCodes[recognizer.selectedItem.representedObject];
    if (!codes.count) return;
    NSString *previous = language.selectedItem.representedObject;
    NSLocale *locale = [[NSLocale alloc] initWithLocaleIdentifier:@"zh_Hant_TW"];
    NSDictionary *names = @{@"zh":@"普通話", @"yue":@"粵語", @"en":@"英語"};
    [language removeAllItems];
    addOption(language, @"自動辨識", @"auto");
    for (NSString *code in codes) {
        NSString *name = names[code] ?: [locale localizedStringForLanguageCode:code] ?: code;
        addOption(language, [NSString stringWithFormat:@"%@ (%@)", name, code], code);
        if ([code isEqual:previous]) [language selectItem:language.lastItem];
    }
}

- (BOOL)usingDeck { return device && device.indexOfSelectedItem == 1; }
- (BOOL)singleSource { return scope.indexOfSelectedItem == 1; }

- (void)changeScope:(id)sender {
    (void)sender;
    ++sourceRequest;
    refreshing = NO;
    sourcePIDs = @{};
    sources.stringValue = @"";
    [sources removeAllItems];
    BOOL remote = [self usingDeck];
    BOOL selectSource = [self singleSource];
    sources.placeholderString = remote ? @"選擇 Deck 上播放中的程式" : @"選擇 Mac 上播放中的程式";
    muteSource.toolTip = selectSource ? @"僅將選定程式的原聲靜音。" : @"擷取期間靜音 Mac 上所有播放程式。";
    refresh.enabled = !worker;
    sources.hidden = refresh.hidden = !selectSource;
    if (selectSource) [self refreshSources:nil];
    else status.stringValue = remote ? @"Deck 全機播放聲音，按「開始」擷取" : @"按「開始」擷取 Mac 的播放聲音";
}

- (void)changeDevice:(id)sender {
    (void)sender;
    [deckDisplay close];
    [desktop hide];
    [self clear:nil];
    BOOL remote = [self usingDeck];
    muteSource.enabled = !remote;
    muteSource.hidden = remote;
    desktopSwitch.title = remote ? @"Deck 字幕" : @"桌面字幕";
    desktopSwitch.state = remote ? NSControlStateValueOn : NSControlStateValueOff;
    [self toggleDesktop:nil];
    [scope selectItemAtIndex:0];
    [self changeScope:nil];
}

- (void)refreshSources:(id)sender {
    (void)sender;
    if (![self singleSource] || refreshing || worker) return;
    BOOL remote = [self usingDeck];
    NSString *connector = remote ? deckConnector : probePath;
    refreshing = YES;
    refresh.enabled = NO;
    NSUInteger request = ++sourceRequest;
    status.stringValue = remote ? @"正在取得 Deck 的播放來源" : @"正在取得 Mac 的播放來源";
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSTask *list = [NSTask new];
        list.executableURL = [NSURL fileURLWithPath:connector];
        list.arguments = @[@"--list-sources"];
        list.standardInput = NSFileHandle.fileHandleWithNullDevice;
        NSPipe *pipe = [NSPipe pipe];
        list.standardOutput = pipe;
        NSArray *items = nil;
        if ([list launchAndReturnError:nil]) {
            NSData *data = [pipe.fileHandleForReading readDataToEndOfFile];
            [list waitUntilExit];
            if (list.terminationStatus == 0 && data.length)
                items = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        }
        NSMutableDictionary *pids = [NSMutableDictionary new];
        if ([items isKindOfClass:NSArray.class]) {
            for (NSDictionary *item in items) {
                if (![item isKindOfClass:NSDictionary.class] || ![item[@"pid"] isKindOfClass:NSNumber.class]) continue;
                NSString *label = [NSString stringWithFormat:@"%@ · %@", stringField(item, @"name"), item[@"pid"]];
                pids[label] = item[@"pid"];
            }
        }
        dispatch_async(dispatch_get_main_queue(), ^{
            if (request != self->sourceRequest) return;
            NSString *was = self->sources.stringValue;
            [self->sources removeAllItems];
            self->sourcePIDs = pids;
            [self->sources addItemsWithObjectValues:[pids.allKeys sortedArrayUsingSelector:@selector(localizedStandardCompare:)]];
            self->sources.stringValue = was;
            self->refreshing = NO;
            self->refresh.enabled = self->worker == nil;
            if (!self->worker) self->status.stringValue = !items ?
                (remote ? @"連不上 Deck，請確認已喚醒且在同一區網" : @"無法取得 Mac 播放來源，請重新整理") :
                (pids.count ? @"選擇播放來源，再按「開始」" : @"請先播放有聲內容，再更新來源");
        });
    });
}

- (void)lockControls:(BOOL)locked {
    sources.enabled = language.enabled = recognizer.enabled = verify.enabled = !locked;
    device.enabled = !locked;
    scope.enabled = namesButton.enabled = !locked;
    muteSource.enabled = !locked && ![self usingDeck];
    refresh.enabled = !locked && !refreshing;
    toggle.title = locked ? @"停止" : @"開始";
    toggle.enabled = YES;
    pause.title = paused ? @"繼續" : @"暫停";
    pause.enabled = locked;
}

- (void)requestStop {
    if (!worker || stopping) return;
    if (pauseRequested && !quitting) {
        [expiry invalidate]; expiry = nil;
        [readingTimer invalidate]; readingTimer = nil;
    } else {
        [self resetReading];
        [self endCurrentCue];
    }
    stopping = YES;
    toggle.enabled = NO;
    pause.enabled = NO;
    status.stringValue = pauseRequested ? @"正在暫停擷取" : @"正在停止擷取";
    if (worker.running) [worker terminate];
}

- (void)toggleCapture:(id)sender {
    (void)sender;
    if (worker) { [self requestStop]; return; }
    if (paused) {
        paused = NO;
        [self resetReading];
        [self endCurrentCue];
        [self lockControls:NO];
        status.stringValue = @"已停止擷取";
        return;
    }
    [self startWorker:NO];
}

- (void)togglePause:(id)sender {
    (void)sender;
    if (paused) { [self startWorker:YES]; return; }
    if (worker && !stopping) { pauseRequested = YES; [self requestStop]; }
}

- (void)startWorker:(BOOL)resume {
    BOOL remote = [self usingDeck], single = [self singleSource];
    NSString *entry = [sources.stringValue stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    NSNumber *pid = sourcePIDs[entry];
    if (single && !pid) {
        status.stringValue = @"請更新並選擇播放來源";
        return;
    }
    NSTask *task = [NSTask new];
    task.executableURL = [NSURL fileURLWithPath:pythonPath];
    NSMutableArray *args = [@[@"-B", scriptPath, @"--json",
                              @"--probe", remote ? deckConnector : probePath,
                              @"--language", language.selectedItem.representedObject,
                              @"--asr", recognizer.selectedItem.representedObject] mutableCopy];
    if (single) [args addObjectsFromArray:@[@"--pid", pid.stringValue]];
    else [args addObject:remote ? @"--all-playback" : @"--system-audio"];
    NSString *names = [NSUserDefaults.standardUserDefaults stringForKey:@"CaptionVocabulary"];
    NSMutableDictionary *environment = [NSProcessInfo.processInfo.environment mutableCopy];
    environment[@"BEING_BRIDGE_VOCABULARY"] = names ?: @"";
    task.environment = environment;
    if (verify.state == NSControlStateValueOn) [args addObject:@"--verify"];
    if (!remote && muteSource.state == NSControlStateValueOn) [args addObject:@"--mute-source"];
    task.arguments = args;
    NSPipe *pipe = [NSPipe pipe];
    task.standardOutput = pipe;
    NSError *error = nil;
    if (![task launchAndReturnError:&error]) {
        status.stringValue = [@"無法啟動字幕程序 · " stringByAppendingString:error.localizedDescription];
        return;
    }
    worker = task;
    stopping = paused = pauseRequested = workerReportedError = NO;
    if (resume) { [self advanceReading]; [self armExpiry]; }
    else [self clear:nil];
    generation++;
    newestCue = 0;
    clearedThrough = 0;
    [discarded removeAllObjects];
    [self lockControls:YES];
    status.stringValue = @"正在連接來源與本機模型";
    // 單一讀取執行緒確保最後一行字幕先於程序結束送到主執行緒。
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSMutableData *pending = [NSMutableData new];
        NSData *newline = [@"\n" dataUsingEncoding:NSUTF8StringEncoding];
        while (YES) {
            @autoreleasepool {
                NSData *chunk = pipe.fileHandleForReading.availableData;
                if (!chunk.length) break;
                [pending appendData:chunk];
                NSRange boundary;
                while ((boundary = [pending rangeOfData:newline options:0 range:NSMakeRange(0, pending.length)]).location != NSNotFound) {
                    NSData *line = [pending subdataWithRange:NSMakeRange(0, boundary.location)];
                    [pending replaceBytesInRange:NSMakeRange(0, NSMaxRange(boundary)) withBytes:NULL length:0];
                    NSDictionary *event = line.length ? [NSJSONSerialization JSONObjectWithData:line options:0 error:nil] : nil;
                    if ([event isKindOfClass:NSDictionary.class]) dispatch_async(dispatch_get_main_queue(), ^{
                        if (task == self->worker && !self->stopping) [self receive:event];
                    });
                }
            }
        }
        [task waitUntilExit];
        dispatch_async(dispatch_get_main_queue(), ^{
            if (task != self->worker) return;
            // 來源自然結束時，最後一份定稿可能剛抵達。讓出字與閱讀計時自行完成。
            self->paused = self->pauseRequested && !self->quitting;
            self->pauseRequested = NO;
            if (self->paused) self->status.stringValue = @"已暫停擷取，先前字幕可回看";
            else if (self->stopping) self->status.stringValue = @"已停止擷取";
            else if (task.terminationStatus != 0) self->status.stringValue = [NSString stringWithFormat:@"%@ · 程序退出 %d", self->status.stringValue, task.terminationStatus];
            else if (!self->workerReportedError) self->status.stringValue = @"擷取已結束";
            self->worker = nil;
            self->stopping = NO;
            [self lockControls:self->paused];
            if (self->quitting) [NSApp replyToApplicationShouldTerminate:YES];
        });
    });
}

- (void)receive:(NSDictionary *)event {
    NSString *type = stringField(event, @"event");
    NSString *message = stringField(event, @"message");
    if ([type isEqual:@"ready"] || [type isEqual:@"status"] || [type isEqual:@"error"]) {
        if ([type isEqual:@"error"]) workerReportedError = YES;
        if (message.length) status.stringValue = message;
        else if ([type isEqual:@"ready"]) status.stringValue = @"正在接收音訊";
        status.toolTip = status.stringValue;
        return;
    }
    if (![type isEqual:@"caption"]) return;
    id key = event[@"id"];
    if (![key isKindOfClass:NSNumber.class] && ![key isKindOfClass:NSString.class]) return;
    NSString *part = [key description];
    NSString *uid = [NSString stringWithFormat:@"%llu/%@", generation, part];
    if ([discarded containsObject:uid] ||
        (clearedThrough && part.longLongValue > 0 && (unsigned long long)part.longLongValue <= clearedThrough)) return;
    NSString *phase = stringField(event, @"phase");
    NSString *previous = captions[uid][@"phase"];
    if ([phase isEqual:@"retracted"]) {
        if (previous && ![previous isEqual:@"draft"]) return;
        [self discardOnly:uid];
        [captions removeObjectForKey:uid];
        [order removeObject:uid];
        if ([uid isEqual:previousCandidate]) previousCandidate = nil;
        if ([uid isEqual:currentCue]) [self endCurrentCue];
        else [self advanceReading];
        [self updateHistory:uid];
        return;
    }
    if (!captions[uid]) {
        if (order.count >= 60) {
            [self discard:order.firstObject];
            [captions removeObjectForKey:order.firstObject];
            [order removeObjectAtIndex:0];
        }
        captions[uid] = [NSMutableDictionary new];
        [order addObject:uid];
    }
    NSMutableDictionary *entry = captions[uid];
    if (([previous isEqual:@"translation_skipped"] && ![phase isEqual:@"review"]) ||
        ([phase isEqual:@"draft"] && previous && ![previous isEqual:@"draft"]) ||
        (([phase isEqual:@"original"] || [phase isEqual:@"translating"]) &&
         ([previous isEqual:@"final"] || [previous isEqual:@"translation_error"]))) return;
    // 來源改口後，舊暫譯（尤其數字和否定）不能再與新原文同時顯示。
    NSString *incoming = stringField(event, @"source");
    NSString *prior = stringField(entry, @"source");
    if (![phase isEqual:@"review"] && incoming.length && prior.length && ![incoming isEqual:prior] &&
        (stringField(entry, @"traditional").length || stringField(entry, @"simplified").length)) {
        [entry removeObjectsForKeys:@[@"traditional", @"simplified"]];
        entry[@"revising"] = @YES;
    }
    if ([phase isEqual:@"translation_error"] || [phase isEqual:@"translation_skipped"]) {
        [entry removeObjectsForKeys:@[@"traditional", @"simplified", @"revising"]];
    }
    if (![phase isEqual:@"review"]) entry[@"phase"] = phase;
    NSArray *fields = [phase isEqual:@"review"] ? @[@"alternate", @"review"] : @[@"source", @"language", @"recognizer"];
    for (NSString *field in fields) {
        if ([event[field] isKindOfClass:NSString.class]) entry[field] = event[field];
    }
    for (NSString *field in @[@"traditional", @"simplified"]) {
        NSString *next = event[field];
        if (![next isKindOfClass:NSString.class]) continue;
        // 同一份原文的串流重送時，避免退回只有幾個字的前綴。
        NSString *shown = stringField(entry, field);
        if ([event[@"partial"] boolValue] && shown.length && ![next hasPrefix:shown]) continue;
        entry[field] = next;
        if (next.length) [entry removeObjectForKey:@"revising"];
    }
    if ([event[@"message"] isKindOfClass:NSString.class])
        entry[[phase isEqual:@"review"] ? @"reviewMessage" : @"message"] = event[@"message"];
    if (![phase isEqual:@"review"]) {
        unsigned long long number = MAX(0LL, part.longLongValue);
        if (![uid isEqual:currentCue] && ((number && number > newestCue) || (!number && !previous))) {
            previousCandidate = desktopExpired ? nil : currentCue;
            [self queueCompletedCue:previousCandidate];
            newestCue = MAX(newestCue, number);
            currentCue = uid;
            lines = @{@"source":[CaptionLine new], @"traditional":[CaptionLine new], @"simplified":[CaptionLine new]};
        }
        if ([currentCue isEqual:uid]) [self presentEntry:entry];
        else [self queueCompletedCue:uid];
        [self advanceReading];
        if (!currentCue) [self armExpiry];
    } else if ([uid isEqual:currentCue] || [uid isEqual:readingCue] || [uid isEqual:previousCandidate]) {
        [self updateDesktop];
    }
    [self updateHistory:uid];
}

- (void)presentEntry:(NSDictionary *)entry {
    NSTimeInterval now = NSProcessInfo.processInfo.systemUptime;
    BOOL animate = !NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion;
    for (NSString *field in lines) {
        lines[field].provisional = [field isEqual:@"source"] ? [entry[@"phase"] isEqual:@"draft"] : ![entry[@"phase"] isEqual:@"final"];
        [lines[field] setText:stringField(entry, field) at:now animate:animate];
    }
    desktopExpired = NO;
    [expiry invalidate];
    expiry = nil;
    if (!animation && animate) {
        animation = [NSTimer timerWithTimeInterval:1.0 / 60 target:self selector:@selector(animate:) userInfo:nil repeats:YES];
        [NSRunLoop.mainRunLoop addTimer:animation forMode:NSRunLoopCommonModes];
    }
    if (!animation) [self armExpiry];
}

- (void)armExpiry {
    if (animation || expiry || (!currentCue && !readingCue) || desktopExpired || paused || pauseRequested) return;
    expiry = [NSTimer timerWithTimeInterval:12 target:self selector:@selector(expireDesktop:) userInfo:nil repeats:NO];
    [NSRunLoop.mainRunLoop addTimer:expiry forMode:NSRunLoopCommonModes];
}

- (void)animate:(NSTimer *)timer {
    NSTimeInterval now = NSProcessInfo.processInfo.systemUptime;
    BOOL changed = NO, pending = NO;
    for (CaptionLine *line in lines.allValues) {
        if ([line advanceAt:now]) changed = YES;
        if ([line needsFrameAt:now]) pending = YES;
    }
    if (changed) [self updateHistory:currentCue];
    if ([self usingDeck]) {
        if (changed) [self updateDesktop];
    } else if (desktopSwitch.state == NSControlStateValueOn) desktop.panel.contentView.needsDisplay = YES;
    if (!pending) { [timer invalidate]; animation = nil; [self armExpiry]; }
}

- (void)expireDesktop:(NSTimer *)timer {
    (void)timer;
    expiry = nil;
    desktopExpired = YES;
    previousCandidate = nil;
    [self advanceReading];
}

- (void)endCurrentCue {
    NSString *old = currentCue;
    [animation invalidate]; animation = nil;
    [expiry invalidate]; expiry = nil;
    currentCue = nil;
    lines = nil;
    previousCandidate = nil;
    desktopExpired = !readingCue && !readingQueue.count;
    [self advanceReading];
    [self armExpiry];
    if (old) [self updateHistory:old];
}

- (void)queueCompletedCue:(NSString *)uid {
    if (!uid || desktopSwitch.state != NSControlStateValueOn || keepPrevious.state != NSControlStateValueOn) return;
    NSMutableDictionary *item = captions[uid];
    if ([item[@"offeredForReading"] boolValue] || !readingText(item).length) return;
    if (![item[@"phase"] isEqual:@"final"] && !sourceFallback(item)) return;
    item[@"offeredForReading"] = @YES;
    if (!currentCue) {
        // 後一句草稿可能已撤回。較早、現在才完成的譯文仍是最後可讀的一句。
        desktopExpired = NO;
        [expiry invalidate]; expiry = nil;
    }
    // 上欄可等候三份定稿。超出時仍可在控制視窗讀到每一份，當句不因閱讀佇列延遲。
    if (readingQueue.count >= 3) [readingQueue removeObjectAtIndex:0];
    [readingQueue addObject:uid];
}

- (void)advanceReading {
    [readingTimer invalidate];
    readingTimer = nil;
    if (paused || pauseRequested) { [self updateDesktop]; return; }
    NSTimeInterval now = NSProcessInfo.processInfo.systemUptime;
    if (readingCue && !captions[readingCue]) { readingCue = nil; readingContent = nil; }
    // 先核對正在看的定稿是否剛更正，再決定能否讓位。
    if (readingCue) [self timeReadingText:readingText(captions[readingCue]) at:now];
    if (!readingCue || now >= readUntil) {
        while (readingQueue.count && !captions[readingQueue.firstObject]) [readingQueue removeObjectAtIndex:0];
        if (readingQueue.count) {
            readingCue = readingQueue.firstObject;
            [readingQueue removeObjectAtIndex:0];
            readingContent = nil;
            [self timeReadingText:readingText(captions[readingCue]) at:now];
        } else if (desktopExpired) {
            readingCue = nil;
            readingContent = nil;
        }
    }
    if (readingCue && (readingQueue.count || desktopExpired) && readUntil > now) {
        readingTimer = [NSTimer timerWithTimeInterval:readUntil - now target:self selector:@selector(readingTimeElapsed:)
                                             userInfo:nil repeats:NO];
        [NSRunLoop.mainRunLoop addTimer:readingTimer forMode:NSRunLoopCommonModes];
    }
    [self updateDesktop];
}

- (void)timeReadingText:(NSString *)text at:(NSTimeInterval)now {
    if ([readingContent isEqual:text]) return;
    readingContent = text;
    // 從完整譯文進入上欄才計時，短句至少三秒，較長的句子最多八秒。
    readUntil = now + MIN(8.0, MAX(3.0, 1.0 + text.length / 6.0));
}

- (void)readingTimeElapsed:(NSTimer *)timer { (void)timer; [self advanceReading]; }

- (void)resetReading {
    [readingTimer invalidate]; readingTimer = nil;
    [readingQueue removeAllObjects];
    previousCandidate = readingCue = readingContent = nil;
    readUntil = 0;
}

- (void)changeReadingMode:(id)sender {
    (void)sender;
    [NSUserDefaults.standardUserDefaults setBool:keepPrevious.state != NSControlStateValueOn forKey:@"DesktopCurrentOnly"];
    if (keepPrevious.state != NSControlStateValueOn) [self resetReading];
    [self updateDesktop];
}

- (void)updateDesktop {
    if (desktopSwitch.state != NSControlStateValueOn) return;
    NSDictionary *live = desktopExpired ? nil : lines;
    BOOL failed = currentCue && sourceFallback(captions[currentCue]);
    BOOL original = showSource.state == NSControlStateValueOn || failed;
    NSMutableArray *visible = [NSMutableArray new];
    if (original) [visible addObject:live[@"source"] ?: blank];
    if (variants.selectedSegment != 1) [visible addObject:live[@"traditional"] ?: blank];
    if (variants.selectedSegment != 0) [visible addObject:live[@"simplified"] ?: blank];
    NSMutableArray *prior = [NSMutableArray new];
    if (keepPrevious.state == NSControlStateValueOn) {
        NSString *uid = readingCue ?: previousCandidate;
        NSDictionary *item = uid ? captions[uid] : nil;
        BOOL fallback = sourceFallback(item);
        NSArray *fields = @[@"traditional", @"simplified"];
        for (NSUInteger i = 0; i < fields.count; i++) {
            if ((i == 0 && variants.selectedSegment == 1) || (i == 1 && variants.selectedSegment == 0)) continue;
            CaptionLine *line = previousLines[i];
            NSString *text = fallback ? (prior.count ? @"" : stringField(item, @"source")) : stringField(item, fields[i]);
            line.provisional = ![item[@"phase"] isEqual:@"final"] && !fallback;
            [line setText:text at:0 animate:NO];
            [prior addObject:line];
        }
    }
    if ([self usingDeck]) {
        [deckDisplay present:@{@"current":[visible valueForKey:@"visibleText"], @"previous":[prior valueForKey:@"visibleText"],
                               @"original":@(original), @"size":@(fontSize)}];
    } else {
        NSDictionary *current = live && currentCue ? captions[currentCue] : nil;
        NSString *notice = [self noticeForEntry:current];
        NSString *previous = readingCue ?: previousCandidate;
        if (!notice.length && previous && prior.count && !desktopExpired) {
            NSString *hint = [self noticeForEntry:captions[previous]];
            if (hint.length) notice = [@"上句 · " stringByAppendingString:hint];
        }
        desktop.notice = notice;
        [desktop displayLines:visible previous:prior showOriginal:original size:fontSize];
    }
}

- (NSString *)noticeForEntry:(NSDictionary *)item {
    if ([item[@"revising"] boolValue]) return @"暫譯修訂中";
    if (sourceFallback(item)) return @"翻譯暫不可用 · 顯示原文";
    if (![item[@"review"] isEqual:@"different"]) return @"";
    NSString *message = stringField(item, @"reviewMessage");
    if ([message isEqual:@"請核對兩份原文"]) return @"複核有差異";
    return message;
}

- (void)updateDesktopControls {
    BOOL remote = [self usingDeck];
    BOOL on = desktopSwitch.state == NSControlStateValueOn;
    desktopMode.selectedSegment = desktop.framed ? 1 : 0;
    desktopMode.hidden = remote;
    desktopMode.enabled = on && !remote;
    moveDesktop.hidden = remote || desktop.framed;
    moveDesktop.enabled = on && !moveDesktop.hidden;
    moveDesktop.title = desktop.positioning ? @"固定位置" : @"調整位置";
}

- (void)changeDesktopMode:(id)sender {
    (void)sender;
    if ([self usingDeck]) return;
    desktop.framed = desktopMode.selectedSegment == 1;
    [self updateDesktopControls];
}

- (void)toggleDesktop:(id)sender {
    (void)sender;
    BOOL on = desktopSwitch.state == NSControlStateValueOn;
    [self updateDesktopControls];
    if ([self usingDeck]) {
        panel.hidesOnDeactivate = NO;
        if (!on) { [deckDisplay close]; [self resetReading]; return; }
        __weak CaptionOverlay *weakSelf = self;
        void (^failure)(void) = ^{
            CaptionOverlay *app = weakSelf;
            if (!app) return;
            app->desktopSwitch.state = NSControlStateValueOff;
            app->status.stringValue = @"Deck 字幕視窗已斷線，重新勾選可再連接";
        };
        if ([deckDisplay openConnector:deckConnector disconnected:failure]) [self updateDesktop];
        else failure();
        return;
    }
    panel.hidesOnDeactivate = on;
    if (on) { [self updateDesktop]; [desktop showOnScreen:panel.screen]; }
    else { [self resetReading]; [desktop hide]; [self updateDesktopControls]; }
}

- (void)moveDesktop:(id)sender {
    (void)sender;
    desktop.positioning = !desktop.positioning;
    moveDesktop.title = desktop.positioning ? @"固定位置" : @"調整位置";
}

- (BOOL)applicationShouldHandleReopen:(NSApplication *)app hasVisibleWindows:(BOOL)visible {
    (void)app; (void)visible;
    if (panel.miniaturized) [panel deminiaturize:nil];
    [panel makeKeyAndOrderFront:nil];
    return YES;
}

static void appendLine(NSMutableAttributedString *text, NSString *line, CGFloat size,
                       NSColor *color, NSFontWeight weight) {
    if (!line.length) return;
    NSDictionary *style = @{NSFontAttributeName:[NSFont systemFontOfSize:size weight:weight],
                            NSForegroundColorAttributeName:color};
    [text appendAttributedString:[[NSAttributedString alloc] initWithString:[line stringByAppendingString:@"\n"]
                                                                 attributes:style]];
}

- (void)redraw:(id)sender {
    (void)sender;
    [self updateDesktop];
    [self updateHistory:nil];
}

- (NSAttributedString *)historyBlock:(NSString *)uid {
    NSMutableAttributedString *display = [NSMutableAttributedString new];
    NSDictionary *item = captions[uid];
    NSString *phase = item[@"phase"];
    BOOL active = [uid isEqual:currentCue];
    BOOL provisional = [phase isEqual:@"original"] && stringField(item, @"traditional").length;
    BOOL draft = provisional || [phase isEqual:@"draft"] || [phase isEqual:@"translating"];
    NSString *(^field)(NSString *) = ^NSString *(NSString *name) {
        if (!active) return stringField(item, name);
        NSString *visible = lines[name].visibleText;
        return visible.length ? visible : @" ";
    };
    if (showSource.state == NSControlStateValueOn || [phase isEqual:@"translation_error"] || [phase isEqual:@"translation_skipped"])
        appendLine(display, field(@"source"), fontSize * 0.81, NSColor.secondaryLabelColor, NSFontWeightRegular);
    NSColor *ink = draft ? NSColor.secondaryLabelColor : NSColor.labelColor;
    NSInteger mode = variants.selectedSegment;
    if (mode != 1) appendLine(display, field(@"traditional"), fontSize, ink, NSFontWeightMedium);
    if (mode != 0) appendLine(display, field(@"simplified"), fontSize, ink, NSFontWeightMedium);
    NSString *note = provisional || [phase isEqual:@"translating"] ? @"暫譯" : (draft ? @"暫定" : @"");
    if ([item[@"revising"] boolValue]) note = @"暫譯修訂中";
    if ([phase isEqual:@"translation_error"]) note = @"翻譯失敗，已保留原文";
    if ([phase isEqual:@"translation_skipped"] && !stringField(item, @"message").length) note = @"未翻譯，已保留原文";
    appendLine(display, (active && !note.length) ? @" " : note, MAX(12, fontSize * 0.62), NSColor.systemOrangeColor, NSFontWeightRegular);
    appendLine(display, stringField(item, @"message"), MAX(12, fontSize * 0.62), NSColor.systemOrangeColor, NSFontWeightRegular);
    NSString *review = stringField(item, @"review");
    note = @"";
    if ([review isEqual:@"different"]) note = [@"複核原文有異　" stringByAppendingString:stringField(item, @"alternate")];
    else if ([review isEqual:@"unavailable"]) note = @"複核暫時無法使用";
    appendLine(display, note, MAX(12, fontSize * 0.62), NSColor.systemOrangeColor, NSFontWeightRegular);
    appendLine(display, stringField(item, @"reviewMessage"), MAX(12, fontSize * 0.62), NSColor.systemOrangeColor, NSFontWeightRegular);
    NSString *code = stringField(item, @"language"), *engine = stringField(item, @"recognizer");
    if (code.length && engine.length && display.length) {
        NSString *hint = [NSString stringWithFormat:@"來源語碼 %@ · 辨識模型 %@", code, engine];
        [display addAttribute:NSToolTipAttributeName value:hint range:NSMakeRange(0, display.length)];
    }
    if (![uid isEqual:order.lastObject]) appendLine(display, @" ", fontSize * 0.3, ink, NSFontWeightRegular);
    return display;
}

- (CGFloat)topOfCharacter:(NSUInteger)index {
    NSLayoutManager *layout = transcript.layoutManager;
    if (index >= transcript.string.length) return NSHeight(transcript.bounds);
    NSRect rect = [layout lineFragmentRectForGlyphAtIndex:[layout glyphIndexForCharacterAtIndex:index] effectiveRange:NULL];
    return transcript.textContainerOrigin.y + NSMinY(rect);
}

- (void)updateHistory:(NSString *)changed {
    BOOL structure = ![order isEqualToArray:historyKeys ?: @[]];
    if (changed && !structure && !captions[changed]) return;
    NSPoint origin = scroll.contentView.bounds.origin;
    BOOL follow = NSMaxY(scroll.documentVisibleRect) >= NSHeight(transcript.bounds) - 18 && !transcript.selectedRange.length;
    // 記住正在回看的片段與它距視窗頂端的像素。較早的補譯或淘汰不應移走這個錨點。
    NSUInteger offset = 0;
    NSString *anchor = nil;
    CGFloat delta = 0;
    if (!follow && transcript.string.length) {
        NSPoint p = NSMakePoint(0, MAX(0, origin.y - transcript.textContainerOrigin.y));
        NSUInteger index = [transcript.layoutManager characterIndexForPoint:p inTextContainer:transcript.textContainer
                                           fractionOfDistanceBetweenInsertionPoints:NULL];
        for (NSString *uid in historyKeys) {
            NSUInteger length = historyBlocks[uid].length;
            if (index < offset + length) { anchor = uid; delta = origin.y - [self topOfCharacter:offset]; break; }
            offset += length;
        }
    }
    offset = 0;
    NSTextStorage *storage = transcript.textStorage;
    if (structure) {
        // 片段只會從尾端加入。移除被撤回或淘汰的片段時也保留其他段落及其選取範圍。
        for (NSString *uid in historyKeys) {
            NSUInteger length = historyBlocks[uid].length;
            if (captions[uid]) { offset += length; continue; }
            [storage deleteCharactersInRange:NSMakeRange(offset, length)];
            [historyBlocks removeObjectForKey:uid];
        }
    }
    offset = 0;
    NSUInteger anchorOffset = NSNotFound;
    for (NSString *uid in order) {
        NSAttributedString *old = historyBlocks[uid];
        if (!changed || structure || [changed isEqual:uid]) {
            NSAttributedString *block = [self historyBlock:uid];
            if (!old || ![block isEqualToAttributedString:old]) {
                [storage replaceCharactersInRange:NSMakeRange(offset, old.length) withAttributedString:block];
            }
            historyBlocks[uid] = block;
        }
        if ([anchor isEqual:uid]) anchorOffset = offset;
        offset += historyBlocks[uid].length;
    }
    if (structure) historyKeys = [order copy];
    [transcript.layoutManager ensureLayoutForTextContainer:transcript.textContainer];
    if (follow && structure && storage.length) {
        [transcript scrollRangeToVisible:NSMakeRange(storage.length, 0)];
    } else {
        if (anchorOffset != NSNotFound) origin.y = [self topOfCharacter:anchorOffset] + delta;
        if (follow && currentCue && [currentCue isEqual:order.lastObject] && [changed isEqual:currentCue]) {
            // 只在新增文字實際跨出視窗時向下跟讀；短修訂不會把整頁拉到底。
            NSUInteger end = storage.length;
            while (end && [[NSCharacterSet whitespaceAndNewlineCharacterSet] characterIsMember:[storage.string characterAtIndex:end - 1]]) end--;
            if (end) origin.y = MAX(origin.y, [self topOfCharacter:end - 1] + fontSize * 1.4 - NSHeight(scroll.contentView.bounds));
        }
        [scroll.contentView scrollToPoint:origin];
        [scroll reflectScrolledClipView:scroll.contentView];
    }
}

- (void)changeSize:(NSButton *)sender {
    fontSize = MIN(46, MAX(15, fontSize + sender.tag * 2));
    [self redraw:sender];
}

- (void)discardOnly:(NSString *)uid {
    // 單一片段可先於較早片段的翻譯結束；不得一併封鎖較早的 ID。
    [discarded addObject:uid];
    if (discarded.count > 120) [discarded removeObjectAtIndex:0];
}

- (void)discard:(NSString *)uid {
    NSString *prefix = [NSString stringWithFormat:@"%llu/", generation];
    if (![uid hasPrefix:prefix]) return;
    NSString *part = [uid substringFromIndex:prefix.length];
    NSRange nonDigits = [part rangeOfCharacterFromSet:NSCharacterSet.decimalDigitCharacterSet.invertedSet];
    if (nonDigits.location == NSNotFound && part.longLongValue > 0) {
        clearedThrough = MAX(clearedThrough, (unsigned long long)part.longLongValue);
    } else {
        [self discardOnly:uid];
    }
}

- (void)clear:(id)sender {
    (void)sender;
    for (NSString *uid in order) [self discard:uid];
    [order removeAllObjects];
    [captions removeAllObjects];
    [self resetReading];
    [self endCurrentCue];
    [self updateHistory:nil];
}

- (BOOL)windowShouldClose:(NSWindow *)sender {
    // 浮動字幕是 NSPanel。來源欄收起系統輔助視窗時，AppKit 也可能回報「最後一個視窗已關閉」。
    // 只有使用者關閉字幕面板時才以關窗操作結束程式。
    if (sender != panel || quitting) return YES;
    [NSApp terminate:self];
    return NO;
}
- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)app {
    (void)app;
    quitting = YES;
    [deckDisplay close];
    if (!worker) return NSTerminateNow;
    [self requestStop];
    return NSTerminateLater;
}
@end

static NSArray<NSString *> *packagedArguments(void) {
    NSURL *resources = NSBundle.mainBundle.resourceURL;
    NSURL *settingsURL = [resources URLByAppendingPathComponent:@"settings.plist"];
    NSDictionary *settings = [NSDictionary dictionaryWithContentsOfURL:settingsURL];
    NSString *runtime = stringField(settings, @"Python"), *probe = stringField(settings, @"Probe");
    if (!probe.length) {
        probe = [NSBundle.mainBundle.bundlePath stringByAppendingPathComponent:
            @"Contents/Helpers/Being Bridge M0.app/Contents/MacOS/BeingBridgeM0Probe"];
    }
    NSString *work = stringField(settings, @"Work"), *tools = stringField(settings, @"Tools");
    NSString *live = [[resources URLByAppendingPathComponent:@"m1/live.py"] path];
    NSFileManager *files = NSFileManager.defaultManager;
    if (!work.isAbsolutePath || !tools.isAbsolutePath ||
        ![files isExecutableFileAtPath:runtime] || ![files isExecutableFileAtPath:probe] ||
        ![files isReadableFileAtPath:live]) return nil;

    NSDictionary *environment = @{
        @"TMPDIR":[work stringByAppendingPathComponent:@"tmp/"],
        @"BEING_BRIDGE_DECK_CONFIG":[work stringByAppendingPathComponent:@"deck.sshconfig"],
        @"XDG_CACHE_HOME":[work stringByAppendingPathComponent:@"cache"],
        @"MPLCONFIGDIR":[work stringByAppendingPathComponent:@"cache/matplotlib"],
        @"NUMBA_CACHE_DIR":[work stringByAppendingPathComponent:@"cache/numba"],
        @"HF_HOME":[work stringByAppendingPathComponent:@"cache/huggingface"],
        @"HF_HUB_OFFLINE":@"1", @"TRANSFORMERS_OFFLINE":@"1", @"HF_HUB_DISABLE_TELEMETRY":@"1",
        @"PYTHONDONTWRITEBYTECODE":@"1", @"TOKENIZERS_PARALLELISM":@"false",
        @"BEING_BRIDGE_PROBE":probe, @"BEING_BRIDGE_ASR_MODEL":stringField(settings, @"Qwen"),
        @"BEING_BRIDGE_WHISPER_MODEL":stringField(settings, @"Whisper"),
        @"BEING_BRIDGE_WHISPER_LIB":stringField(settings, @"WhisperLibrary"),
        @"BEING_BRIDGE_OLLAMA_PORT":stringField(settings, @"OllamaPort").length ? settings[@"OllamaPort"] : @"11434",
        @"PATH":[tools stringByAppendingString:@":/usr/bin:/bin:/usr/sbin:/sbin"]
    };
    for (NSString *key in environment)
        if (setenv(key.UTF8String, [environment[key] UTF8String], 1) != 0) return nil;
    return @[NSBundle.mainBundle.executablePath, runtime, live, probe];
}

int main(int argc, const char *argv[]) {
    (void)argv;
    @autoreleasepool {
        if (argc != 1 && argc != 4) {
            fprintf(stderr, "Usage: overlay PYTHON LIVE_PY PROBE\n");
            return 64;
        }
        NSApplication *app = NSApplication.sharedApplication;
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        NSArray *arguments = argc == 1 ? packagedArguments() : NSProcessInfo.processInfo.arguments;
        if (!arguments) {
            NSAlert *notice = [NSAlert new];
            notice.messageText = @"找不到字幕所需的工作檔";
        notice.informativeText = @"請接上建置時使用的工作碟，並確認本機 Python 環境仍在原位置。";
            [notice runModal];
            return 1;
        }
        __attribute__((objc_precise_lifetime)) CaptionOverlay *delegate =
            [[CaptionOverlay alloc] initWithArguments:arguments];
        app.delegate = delegate;
        [app run];
    }
    return 0;
}
