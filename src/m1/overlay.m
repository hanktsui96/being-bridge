// AppKit 浮動字幕視窗。腳本與探針的絕對路徑由啟動器傳入。
#import <Cocoa/Cocoa.h>
#import "DesktopCaptions.h"
#import "DeckDisplay.h"
#import "CaptionWorkspace.h"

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

static void menuStyle(NSPopUpButton *menu, NSString *name, NSString *symbol) {
    menu.bordered = NO;
    menu.font = [NSFont systemFontOfSize:14 weight:NSFontWeightMedium];
    menu.accessibilityLabel = name;
    for (NSMenuItem *item in menu.itemArray)
        item.image = BridgeSymbol(symbol, 14, NSFontWeightMedium);
}

static NSButton *iconButton(NSString *symbol, NSString *description, id target, SEL action) {
    NSButton *item = [NSButton buttonWithImage:BridgeSymbol(symbol, 15, NSFontWeightRegular) target:target action:action];
    item.toolTip = description;
    item.accessibilityLabel = description;
    item.bordered = NO;
    [item.widthAnchor constraintEqualToConstant:30].active = YES;
    [item.heightAnchor constraintEqualToConstant:30].active = YES;
    return item;
}

static void addOption(NSPopUpButton *menu, NSString *title, NSString *code) {
    [menu addItemWithTitle:title];
    menu.lastItem.representedObject = code;
}

@interface CaptionOverlay : NSObject <NSApplicationDelegate, NSWindowDelegate, NSToolbarDelegate> {
    NSString *pythonPath, *scriptPath, *probePath, *deckConnector;
    NSPopUpButton *device, *scope;
    DeckDisplay *deckDisplay;
    NSUInteger sourceRequest;
    NSPanel *panel;
    NSComboBox *sources;
    NSDictionary<NSString *, NSNumber *> *sourcePIDs;
    NSPopUpButton *language, *recognizer;
    NSButton *refresh, *toggle, *pause, *moveDesktop, *clearButton, *settingsButton;
    NSSwitch *desktopSwitch, *keepPrevious, *verify, *showSource, *muteSource;
    NSTextField *desktopLabel;
    NSStackView *sourcePicker, *desktopOptions;
    NSPopover *preferences;
    CaptionWorkspace *workspace;
    BOOL receiving, pickingLanguage, pendingLanguageRefresh;
    NSSegmentedControl *desktopMode;
    DesktopCaptions *desktop;
    NSString *currentCue;
    unsigned long long newestCue;
    NSDictionary<NSString *, CaptionLine *> *lines;
    CaptionLine *blank;
    NSTimer *expiry;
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
    NSButton *backToLive;
    BOOL readingHistory, changingTranscript;
    NSSize viewportSize;
    NSTextView *transcript;
    NSTextField *status;
    NSButton *namesButton, *health;
    NSToolbarItem *healthItem;
    NSPopUpButton *presets;
    NSTask *worker;
    NSMutableSet<NSTask *> *startupChecks;
    NSUInteger startingChecks;
    NSMutableArray<NSString *> *order;
    NSMutableDictionary<NSString *, NSMutableDictionary *> *captions;
    NSMutableOrderedSet<NSString *> *discarded;
    NSMutableDictionary<NSString *, NSString *> *pendingSources;
    CGFloat fontSize;
    BOOL stopping, quitting, refreshing, paused, pauseRequested, workerReportedError;
    unsigned long long generation, clearedThrough;
}
@property(nonatomic) BOOL environmentCheckOnly;
- (instancetype)initWithArguments:(NSArray<NSString *> *)args;
@end

// 給本機更新工具的結果只含版本與狀態，不輸出工作碟路徑、模型清單或字幕。
static void writeEnvironmentStatus(NSDictionary *report, BOOL timedOut) {
    NSDictionary *info = NSBundle.mainBundle.infoDictionary;
    BOOL ready = !timedOut && [report[@"ok"] isEqual:@YES];
    NSDictionary *result = @{@"ready": @(ready), @"timedOut": @(timedOut),
        @"version": stringField(info, @"CFBundleShortVersionString"),
        @"build": stringField(info, @"CFBundleVersion")};
    NSData *data = [NSJSONSerialization dataWithJSONObject:result options:0 error:nil];
    if (data.length) {
        fwrite(data.bytes, 1, data.length, stdout);
        fputc('\n', stdout);
        fflush(stdout);
    }
}

@implementation CaptionOverlay
- (instancetype)initWithArguments:(NSArray<NSString *> *)args {
    if ((self = [super init])) {
        pythonPath = args[1]; scriptPath = args[2]; probePath = args[3];
        startupChecks = [NSMutableSet new];
        order = [NSMutableArray new];
        captions = [NSMutableDictionary new];
        pendingSources = [NSMutableDictionary new];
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
    if (self.environmentCheckOnly) {
        // 由使用者啟動的更新檢查允許較長的授權時間。此模式不建立收音或字幕控制項。
        [self runEnvironmentCheck:90 completion:^(NSDictionary *report, BOOL timedOut) {
            writeEnvironmentStatus(report, timedOut);
            [NSApp terminate:self];
        }];
        return;
    }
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
    panel = [[NSPanel alloc] initWithContentRect:NSMakeRect(0, 0, 842, 448)
                                      styleMask:(NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                                                 NSWindowStyleMaskResizable | NSWindowStyleMaskMiniaturizable)
                                        backing:NSBackingStoreBuffered defer:NO];
    NSString *version = [NSBundle.mainBundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"];
    panel.title = version.length ? [NSString stringWithFormat:@"Being Bridge %@ · 即時字幕", version]
                                 : @"Being Bridge · 即時字幕";
    panel.level = NSFloatingWindowLevel;
    panel.hidesOnDeactivate = NO;
    panel.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary;
    panel.contentMinSize = NSMakeSize(668, 336);
    panel.toolbarStyle = NSWindowToolbarStyleUnified;
    panel.titlebarSeparatorStyle = NSTitlebarSeparatorStyleNone;
    panel.titlebarAppearsTransparent = YES;
    panel.backgroundColor = [NSColor colorWithName:@"CaptionBackground" dynamicProvider:^NSColor *(NSAppearance *style) {
        BOOL dark = [[style bestMatchFromAppearancesWithNames:@[NSAppearanceNameAqua, NSAppearanceNameDarkAqua]]
            isEqual:NSAppearanceNameDarkAqua];
        return dark ? [NSColor colorWithSRGBRed:.145 green:.151 blue:.17 alpha:1] :
                      [NSColor colorWithSRGBRed:.951 green:.955 blue:.964 alpha:1];
    }];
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
    toggle.bezelStyle = NSBezelStyleFlexiblePush;
    toggle.controlSize = NSControlSizeLarge;
    toggle.imagePosition = NSImageLeading;
    toggle.imageHugsTitle = YES;
    toggle.font = [NSFont systemFontOfSize:15 weight:NSFontWeightSemibold];
    [toggle.widthAnchor constraintEqualToConstant:105].active = YES;
    [toggle.heightAnchor constraintEqualToConstant:38].active = YES;
    pause.imagePosition = NSImageLeading;
    pause.imageHugsTitle = YES;
    pause.controlSize = NSControlSizeLarge;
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
    if (device) {
        menuStyle(device, @"播放裝置", @"desktopcomputer");
        device.lastItem.image = BridgeSymbol(@"gamecontroller", 14, NSFontWeightMedium);
        [sourceControls addObject:device];
    }
    scope = [NSPopUpButton new];
    [scope addItemsWithTitles:@[@"全機聲音", @"單一程式"]];
    scope.target = self;
    scope.action = @selector(changeScope:);
    menuStyle(scope, @"擷取範圍", @"speaker.wave.2");
    sources.accessibilityLabel = @"播放來源";
    refresh.image = BridgeSymbol(@"arrow.clockwise", 12, NSFontWeightMedium);
    refresh.imagePosition = NSImageLeading;
    sourcePicker = BridgeRow(@[sources, refresh], 10);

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
    menuStyle(language, @"原文語言", @"globe");
    NSNotificationCenter *notifications = NSNotificationCenter.defaultCenter;
    [notifications addObserver:self selector:@selector(languageMenuTracking:) name:NSMenuDidBeginTrackingNotification object:language.menu];
    [notifications addObserver:self selector:@selector(languageMenuTracking:) name:NSMenuDidEndTrackingNotification object:language.menu];
    recognizer.accessibilityLabel = @"辨識模型";
    verify = BridgeSwitch(@"自動複核與修正", nil, NULL);
    verify.toolTip = @"兩個本機模型比對原文，有分歧時自動重聽。確認修正後同步更新譯文。";
    verify.state = NSControlStateValueOn;
    showSource = BridgeSwitch(@"顯示原文", self, @selector(redraw:));
    showSource.state = NSControlStateValueOn;
    muteSource = BridgeSwitch(@"靜音原聲", self, @selector(updateMuteIndicator:));
    muteSource.toolTip = @"開啟時，擷取期間會靜音 Mac 的播放聲音，字幕繼續更新。";
    keepPrevious = BridgeSwitch(@"保留上句", self, @selector(changeReadingMode:));
    keepPrevious.state = ![NSUserDefaults.standardUserDefaults boolForKey:@"DesktopCurrentOnly"];
    keepPrevious.toolTip = @"桌面字幕上方保留前句中文，下方繼續顯示當句。";
    preferences = BridgePreferences(recognizer, verify, muteSource, showSource, keepPrevious);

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
    transcript.textContainerInset = NSMakeSize(16, 13);
    transcript.accessibilityLabel = @"字幕紀錄";
    scroll.documentView = transcript;
    backToLive = button(@"回到即時", self, @selector(returnToLive:));
    backToLive.image = BridgeSymbol(@"arrow.down.circle.fill", 14, NSFontWeightMedium);
    backToLive.imagePosition = NSImageLeading;
    backToLive.bezelStyle = NSBezelStyleFlexiblePush;
    backToLive.bezelColor = NSColor.controlAccentColor;
    backToLive.controlSize = NSControlSizeSmall;
    backToLive.font = [NSFont systemFontOfSize:12 weight:NSFontWeightSemibold];
    backToLive.hidden = YES;
    backToLive.toolTip = @"跳到最新字幕，並跟隨後續翻譯。";
    backToLive.accessibilityLabel = @"回到即時";
    scroll.contentView.postsBoundsChangedNotifications = YES;
    [notifications addObserver:self selector:@selector(historyPositionChanged:)
                          name:NSViewBoundsDidChangeNotification object:scroll.contentView];
    [notifications addObserver:self selector:@selector(historyPositionChanged:)
                          name:NSTextViewDidChangeSelectionNotification object:transcript];
    status = [NSTextField labelWithString:@""];
    status.lineBreakMode = NSLineBreakByTruncatingTail;
    status.allowsExpansionToolTips = YES;
    status.textColor = NSColor.secondaryLabelColor;
    [status setContentCompressionResistancePriority:200 forOrientation:NSLayoutConstraintOrientationHorizontal];
    variants = [NSSegmentedControl segmentedControlWithLabels:@[@"繁體", @"簡體", @"繁＋簡"]
                                                 trackingMode:NSSegmentSwitchTrackingSelectOne
                                                       target:self action:@selector(redraw:)];
    variants.selectedSegment = 0;
    variants.accessibilityLabel = @"中文顯示方式";
    for (NSInteger i = 0; i < 3; ++i) [variants setWidth:i == 2 ? 61 : 51 forSegment:i];
    desktop = [DesktopCaptions new];
    desktopLabel = [NSTextField labelWithString:@"桌面字幕"];
    desktopLabel.font = [NSFont systemFontOfSize:13 weight:NSFontWeightMedium];
    desktopSwitch = BridgeSwitch(@"桌面字幕", self, @selector(toggleDesktop:));
    desktopSwitch.toolTip = @"在其他視窗上方顯示字幕。";
    desktopMode = [NSSegmentedControl segmentedControlWithLabels:@[@"滑鼠穿透", @"透明字幕框"]
        trackingMode:NSSegmentSwitchTrackingSelectOne target:self action:@selector(changeDesktopMode:)];
    desktopMode.accessibilityLabel = @"桌面字幕模式";
    [desktopMode setToolTip:@"直接點擊字幕下方的影片。" forSegment:0];
    [desktopMode setToolTip:@"拖曳框內移動，拉右下角可連同文字一起縮放。" forSegment:1];
    moveDesktop = button(@"調整位置", self, @selector(moveDesktop:));
    desktopOptions = BridgeRow(@[desktopMode, moveDesktop, [NSView new]], 10);
    [self updateDesktopControls];
    __weak NSButton *moveButton = moveDesktop;
    desktop.didPosition = ^{ moveButton.title = @"調整位置"; };
    namesButton = iconButton(@"book.closed", @"專名詞庫", self, @selector(editNames:));
    settingsButton = iconButton(@"slider.horizontal.3", @"字幕設定", self, @selector(openSettings:));
    [appItem.submenu insertItemWithTitle:@"字幕設定…" action:@selector(openSettings:) keyEquivalent:@"," atIndex:0].target = self;
    [appItem.submenu insertItem:NSMenuItem.separatorItem atIndex:1];
    health = button(@"檢查環境", self, @selector(checkEnvironment:));
    health.imagePosition = NSImageLeading;
    health.imageHugsTitle = YES;
    health.bordered = NO;
    health.font = [NSFont systemFontOfSize:12 weight:NSFontWeightMedium];
    health.contentTintColor = NSColor.secondaryLabelColor;
    [health.widthAnchor constraintEqualToConstant:114].active = YES;
    NSToolbar *toolbar = [[NSToolbar alloc] initWithIdentifier:@"CaptionToolbar"];
    toolbar.delegate = self;
    toolbar.displayMode = NSToolbarDisplayModeIconOnly;
    if (@available(macOS 15.0, *)) toolbar.allowsDisplayModeCustomization = NO;
    panel.toolbar = toolbar;

    presets = [[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:YES];
    [presets addItemsWithTitles:@[@"字幕樣式", @"電影 · 中文雙句", @"遊戲 · 精簡單句", @"會議 · 雙語對照"]];
    menuStyle(presets, @"字幕樣式", @"paintbrush");
    NSArray *icons = @[@"film", @"gamecontroller", @"person.2"];
    for (NSUInteger i = 0; i < icons.count; ++i)
        presets.itemArray[i + 1].image = BridgeSymbol(icons[i], 14, NSFontWeightMedium);
    presets.target = self;
    presets.action = @selector(applyPreset:);
    NSSegmentedControl *sizes = [NSSegmentedControl segmentedControlWithImages:
        @[BridgeSymbol(@"textformat.size.smaller", 14, NSFontWeightMedium),
          BridgeSymbol(@"textformat.size.larger", 14, NSFontWeightMedium)]
        trackingMode:NSSegmentSwitchTrackingMomentary target:self action:@selector(changeSize:)];
    sizes.accessibilityLabel = @"字幕字級";
    [sizes setToolTip:@"縮小字級" forSegment:0];
    [sizes setToolTip:@"放大字級" forSegment:1];
    [sizes setWidth:34 forSegment:0]; [sizes setWidth:34 forSegment:1];
    clearButton = iconButton(@"trash", @"清除字幕", self, @selector(clear:));
    clearButton.enabled = NO;
    [sourceControls addObjectsFromArray:@[scope, BridgeRule(YES), language, [NSView new], variants]];
    [language.widthAnchor constraintLessThanOrEqualToConstant:155].active = YES;
    [language setContentCompressionResistancePriority:500 forOrientation:NSLayoutConstraintOrientationHorizontal];
    workspace = [[CaptionWorkspace alloc] initWithScroll:scroll status:status
        routing:BridgeRow(sourceControls, 9) sourcePicker:sourcePicker returnButton:backToLive];
    NSStackView *footer = BridgeRow(@[desktopSwitch, desktopLabel, BridgeRule(YES), presets, sizes,
                                      clearButton, [NSView new], pause, toggle], 10);
    NSStackView *bottom = [NSStackView stackViewWithViews:@[desktopOptions, footer]];
    bottom.orientation = NSUserInterfaceLayoutOrientationVertical;
    bottom.alignment = NSLayoutAttributeLeading;
    bottom.spacing = 10;
    NSView *content = panel.contentView;
    for (NSView *view in @[workspace, bottom]) {
        view.translatesAutoresizingMaskIntoConstraints = NO;
        [content addSubview:view];
        [view.leadingAnchor constraintEqualToAnchor:content.leadingAnchor constant:15].active = YES;
        [view.trailingAnchor constraintEqualToAnchor:content.trailingAnchor constant:-15].active = YES;
    }
    [NSLayoutConstraint activateConstraints:@[
        [workspace.topAnchor constraintEqualToAnchor:content.topAnchor constant:3],
        [footer.widthAnchor constraintEqualToAnchor:bottom.widthAnchor],
        [desktopOptions.widthAnchor constraintEqualToAnchor:bottom.widthAnchor],
        [bottom.topAnchor constraintEqualToAnchor:workspace.bottomAnchor constant:14],
        [bottom.bottomAnchor constraintEqualToAnchor:content.bottomAnchor constant:-15],
    ]];
    [self lockControls:NO];
    [self changeScope:nil];
    [panel center];
    [self loadLanguageCodes];
    [panel makeKeyAndOrderFront:nil];
    [NSApp activate];
    [self checkEnvironment:nil];
}

- (NSArray<NSToolbarItemIdentifier> *)toolbarDefaultItemIdentifiers:(NSToolbar *)toolbar {
    (void)toolbar;
    return @[NSToolbarFlexibleSpaceItemIdentifier, @"Health", NSToolbarSpaceItemIdentifier, @"Names", @"Settings"];
}

- (NSArray<NSToolbarItemIdentifier> *)toolbarAllowedItemIdentifiers:(NSToolbar *)toolbar {
    return [self toolbarDefaultItemIdentifiers:toolbar];
}

- (NSToolbarItem *)toolbar:(NSToolbar *)toolbar itemForItemIdentifier:(NSToolbarItemIdentifier)identifier
   willBeInsertedIntoToolbar:(BOOL)insert {
    (void)toolbar; (void)insert;
    NSButton *control = @{@"Health":health, @"Names":namesButton, @"Settings":settingsButton}[identifier];
    if (!control) return nil;
    NSToolbarItem *item = [[NSToolbarItem alloc] initWithItemIdentifier:identifier];
    item.label = control.accessibilityLabel ?: control.title;
    item.view = control;
    item.toolTip = control.toolTip;
    if (control == health) healthItem = item;
    item.autovalidates = NO;
    return item;
}

- (void)openSettings:(id)sender {
    (void)sender;
    if (preferences.shown) { [preferences performClose:nil]; return; }
    [preferences showRelativeToRect:settingsButton.bounds ofView:settingsButton preferredEdge:NSRectEdgeMinY];
}

- (void)updateWorkspace {
    clearButton.enabled = order.count > 0;
    [workspace showCount:order.count listening:worker != nil paused:paused ready:receiving error:workerReportedError];
}

// 首次授權可能讓子程序停在系統載入階段。檢查和讀取都在背景執行，
// 主執行緒負責判定結果、逾時和退出。已取消的檢查不能覆寫重試的結果。
- (void)runStartupCheck:(NSTask *)task timeout:(NSTimeInterval)seconds
             completion:(void (^)(NSDictionary *, BOOL))completion {
    if (quitting) return;
    NSPipe *pipe = [NSPipe pipe];
    task.standardInput = task.standardError = NSFileHandle.fileHandleWithNullDevice;
    task.standardOutput = pipe;
    [startupChecks addObject:task];
    startingChecks++;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        BOOL launched = [task launchAndReturnError:nil];
        dispatch_async(dispatch_get_main_queue(), ^{
            self->startingChecks--;
            if (![self->startupChecks containsObject:task] && task.running) [task terminate];
            if (self->quitting && !self->startingChecks && !self->worker)
                [NSApp replyToApplicationShouldTerminate:YES];
        });
        NSDictionary *result = nil;
        if (launched) {
            NSData *data = [pipe.fileHandleForReading readDataToEndOfFile];
            [task waitUntilExit];
            if (!task.terminationStatus && data.length)
                result = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        }
        dispatch_async(dispatch_get_main_queue(), ^{
            if (![self->startupChecks containsObject:task]) return;
            [self->startupChecks removeObject:task];
            completion([result isKindOfClass:NSDictionary.class] ? result : nil, NO);
        });
    });
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(seconds * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
        if (![self->startupChecks containsObject:task]) return;
        [self->startupChecks removeObject:task];
        if (task.running) [task terminate];
        completion(nil, YES);
    });
}

- (void)runEnvironmentCheck:(NSTimeInterval)timeout completion:(void (^)(NSDictionary *, BOOL))completion {
    NSTask *check = [NSTask new];
    check.executableURL = [NSURL fileURLWithPath:pythonPath];
    NSString *script = [scriptPath.stringByDeletingLastPathComponent stringByAppendingPathComponent:@"preflight.py"];
    check.arguments = @[@"-B", script];
    [self runStartupCheck:check timeout:timeout completion:completion];
}

- (void)checkEnvironment:(id)sender {
    if (quitting || !health.enabled) return;
    health.enabled = NO;
    health.title = @"檢查中…";
    healthItem.label = health.accessibilityLabel = health.title;
    health.image = BridgeSymbol(@"ellipsis.circle", 13, NSFontWeightMedium);
    healthItem.toolTip = health.toolTip = @"正在檢查本機模型與翻譯服務。若 macOS 詢問，請允許讀取模型所在的工作碟。";
    BOOL showReport = sender != nil;
    [self runEnvironmentCheck:15 completion:^(NSDictionary *report, BOOL timedOut) {
        NSArray *details = report[@"details"];
        if (!details.count) details = @[timedOut ? @"本機檢查逾時。" : @"無法啟動本機檢查。",
            @"請確認工作碟已連接，並允許 Being Bridge 讀取工作碟。若已授權，請確認本機 Python 與模型路徑。"];
        NSString *body = [[details componentsJoinedByString:@"\n"] stringByAppendingString:
            @"\n\n只檢查檔案與本機服務。按「開始」時才會嘗試擷取和確認系統授權。"];
        BOOL ok = [report[@"ok"] boolValue];
        self->health.title = ok ? @"環境已就緒" : (timedOut ? @"檢查逾時" : @"檢查環境");
        self->health.image = [BridgeSymbol(ok ? @"checkmark.circle" : @"exclamationmark.triangle", 14,
            NSFontWeightMedium) imageWithSymbolConfiguration:[NSImageSymbolConfiguration
                configurationWithPaletteColors:@[ok ? NSColor.systemGreenColor : NSColor.systemOrangeColor]]];
        self->healthItem.label = self->health.accessibilityLabel = self->health.title;
        self->healthItem.toolTip = self->health.toolTip = body;
        self->health.enabled = YES;
        if (!showReport) return;
        NSAlert *alert = [NSAlert new];
        alert.messageText = @"本機環境檢查";
        alert.informativeText = body;
        [alert addButtonWithTitle:@"完成"];
        [alert addButtonWithTitle:@"重新檢查"];
        [alert beginSheetModalForWindow:self->panel completionHandler:^(NSModalResponse result) {
            if (result == NSAlertSecondButtonReturn) [self checkEnvironment:self->health];
        }];
    }];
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
    NSURL *url = [NSBundle.mainBundle URLForResource:@"languages" withExtension:@"plist"];
    NSDictionary *bundled = url ? [NSDictionary dictionaryWithContentsOfURL:url] : nil;
    if ([bundled[@"auto"] count] && [bundled[@"qwen"] count] && [bundled[@"whisper"] count]) {
        languageCodes = bundled;
        [self updateLanguages:nil];
        return;
    }
    // 直接以未打包的執行檔開發時，仍可從指定的辨識器讀取清單。
    NSTask *task = [NSTask new];
    task.executableURL = [NSURL fileURLWithPath:pythonPath];
    task.currentDirectoryURL = [NSURL fileURLWithPath:scriptPath.stringByDeletingLastPathComponent];
    task.arguments = @[@"-B", @"-c", @"import json; from asr import QWEN_LANGUAGES as q, WHISPER_LANGUAGES as w; print(json.dumps({'auto':sorted(set(q)|set(w)),'qwen':sorted(q),'whisper':sorted(w)}))"];
    [self runStartupCheck:task timeout:15 completion:^(NSDictionary *codes, BOOL timedOut) {
        if (!codes || timedOut) return;
        self->languageCodes = codes;
        [self updateLanguages:nil];
    }];
}

- (void)languageMenuTracking:(NSNotification *)notification {
    pickingLanguage = [notification.name isEqual:NSMenuDidBeginTrackingNotification];
    if (!pickingLanguage && pendingLanguageRefresh)
        dispatch_async(dispatch_get_main_queue(), ^{ [self updateLanguages:nil]; });
}

- (void)updateLanguages:(id)sender {
    (void)sender;
    // 載入中的語言清單不可抽換正在選取的選單項目。
    pendingLanguageRefresh = pickingLanguage;
    if (pickingLanguage) return;
    NSString *model = recognizer.selectedItem.representedObject ?: @"auto";
    NSArray *codes = languageCodes[model];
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
    menuStyle(language, @"原文語言", @"globe");
}

- (BOOL)usingDeck { return device && device.indexOfSelectedItem == 1; }
- (BOOL)singleSource { return scope.indexOfSelectedItem == 1; }

- (void)updateMuteIndicator:(id)sender {
    (void)sender;
    BOOL muted = ![self usingDeck] && muteSource.state == NSControlStateValueOn;
    scope.itemArray[0].image = BridgeSymbol(muted ? @"speaker.slash.fill" : @"speaker.wave.2", 14, NSFontWeightMedium);
    scope.itemArray[1].image = BridgeSymbol(muted ? @"speaker.slash.fill" : @"macwindow", 14, NSFontWeightMedium);
    scope.accessibilityLabel = muted ? @"擷取範圍，靜音原聲已開啟" : @"擷取範圍";
    scope.toolTip = muted ? @"已選擇靜音原聲，請至「字幕設定」調整。" :
        @"全機包含同時播放的其他聲音。單一程式可只聽指定播放器。";
}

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
    muteSource.toolTip = remote ? @"掌機模式無法靜音原聲。" :
        selectSource ? @"僅將選定程式的原聲靜音。" : @"擷取期間靜音 Mac 上所有播放程式。";
    [self updateMuteIndicator:nil];
    if (workerReportedError && !worker) { workerReportedError = NO; [self updateWorkspace]; }
    refresh.enabled = !worker;
    sourcePicker.hidden = sources.hidden = refresh.hidden = !selectSource;
    if (selectSource) [self refreshSources:nil];
    else status.stringValue = remote ? @"按「開始」，將 Steam Deck 的播放聲音轉為字幕" : @"按「開始」，將 Mac 的播放聲音轉為字幕";
}

- (void)changeDevice:(id)sender {
    (void)sender;
    [deckDisplay close];
    [desktop hide];
    [self clear:nil];
    BOOL remote = [self usingDeck];
    muteSource.enabled = !remote;
    desktopLabel.stringValue = remote ? @"Deck 字幕" : @"桌面字幕";
    desktopSwitch.accessibilityLabel = desktopLabel.stringValue;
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
    pause.hidden = !locked;
    pause.enabled = locked;
    pause.image = BridgeSymbol(paused ? @"play.fill" : @"pause.fill", 12, NSFontWeightMedium);
    toggle.image = BridgeSymbol(locked ? @"stop.fill" : @"play.fill", 13, NSFontWeightMedium);
    toggle.accessibilityLabel = toggle.title;
    pause.accessibilityLabel = pause.title;
    toggle.bezelColor = locked ? NSColor.systemRedColor : NSColor.controlAccentColor;
    [self updateWorkspace];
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
    stopping = paused = pauseRequested = workerReportedError = receiving = NO;
    if (resume) { [self advanceReading]; [self armExpiry]; }
    else [self clear:nil];
    generation++;
    [pendingSources removeAllObjects];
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
            if (self->quitting && !self->startingChecks) [NSApp replyToApplicationShouldTerminate:YES];
        });
    });
}

- (void)receive:(NSDictionary *)event {
    NSString *type = stringField(event, @"event");
    NSString *message = stringField(event, @"message");
    if ([type isEqual:@"ready"] || [type isEqual:@"status"] || [type isEqual:@"error"]) {
        if ([type isEqual:@"error"]) workerReportedError = YES;
        if ([type isEqual:@"ready"]) receiving = YES;
        [self updateWorkspace];
        if (message.length) status.stringValue = message;
        else if ([type isEqual:@"ready"]) status.stringValue = @"正在接收音訊";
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
    // 舊版串流會先送出原文，再送出多個逐漸增長的中譯。定稿之後不再接受暫譯。
    NSDictionary *previous = captions[uid];
    NSString *prior = stringField(previous, @"phase");
    BOOL draft = [phase isEqual:@"draft"];
    BOOL translating = [phase isEqual:@"translating"];
    BOOL progressing = [phase isEqual:@"progress"];
    BOOL partial = [event[@"partial"] boolValue];
    if (previous && ([prior isEqual:@"final"] || sourceFallback(previous))) return;
    if (partial && !draft && !translating) return;
    NSString *incoming = stringField(event, @"source");
    if ([phase isEqual:@"original"]) {
        if (pendingSources.count >= 8 && !pendingSources[uid]) {
            NSString *oldest = [pendingSources.allKeys sortedArrayUsingSelector:@selector(localizedStandardCompare:)].firstObject;
            [pendingSources removeObjectForKey:oldest];
        }
        if (incoming.length) pendingSources[uid] = incoming;
        return;
    }
    if ([phase isEqual:@"retracted"]) {
        if (pendingSources[uid] || [prior isEqual:@"translating"]) return;
        [pendingSources removeObjectForKey:uid];
        [self discardOnly:uid];
        if (previous) {
            [captions removeObjectForKey:uid];
            [order removeObject:uid];
            if ([currentCue isEqual:uid]) [self endCurrentCue];
            [self updateHistory:uid];
        }
        return;
    }
    BOOL preview = draft || translating || progressing;
    if (!preview && ![phase isEqual:@"final"] && !sourceFallback(event)) return;
    NSString *source = incoming.length ? incoming : pendingSources[uid];
    NSMutableDictionary *entry = [event mutableCopy];
    if (source.length) entry[@"source"] = source;
    if (sourceFallback(entry)) [entry removeObjectsForKeys:@[@"traditional", @"simplified"]];
    if (!readingText(entry).length) return;
    unsigned long long number = MAX(0LL, part.longLongValue);
    if (preview) {
        if (number < newestCue || !source.length) return;
        if (translating) {
            if (![source isEqual:pendingSources[uid]]) return;
        } else if (pendingSources[uid] || [prior isEqual:@"translating"]) return;
        // 原文有新版本時先保留上一對字幕。新譯文從頭串流時，不能先抹掉已讀文字。
        for (NSString *field in @[@"traditional", @"simplified"]) {
            NSString *text = stringField(entry, field);
            if (!text.length) return;
            if (previous && (partial || progressing) && ![text hasPrefix:stringField(previous, field)]) return;
        }
        if (previous && progressing && ![source hasPrefix:stringField(previous, @"source")]) return;
        if (previous && [readingText(previous) isEqual:readingText(entry)] &&
            [stringField(previous, @"simplified") isEqual:stringField(entry, @"simplified")] &&
            (partial || [source isEqual:stringField(previous, @"source")])) return;
    } else {
        [pendingSources removeObjectForKey:uid];
    }
    if (previous) {
        captions[uid] = entry;
        if ([uid isEqual:currentCue]) {
            [self presentEntry:entry];
            [self updateDesktop];
        }
        [self updateHistory:uid];
        return;
    }

    // 遲到的定稿按原順序補進紀錄，不能搶走當句或倒放到桌面上欄。
    NSUInteger index = order.count;
    if (number && number <= newestCue) {
        NSString *prefix = [NSString stringWithFormat:@"%llu/", generation];
        while (index) {
            NSString *earlier = order[index - 1];
            if (![earlier hasPrefix:prefix] || [earlier substringFromIndex:prefix.length].longLongValue <= (long long)number) break;
            index--;
        }
    }
    captions[uid] = entry;
    [order insertObject:uid atIndex:index];
    if (order.count > 60) {
        [self discard:order.firstObject];
        [captions removeObjectForKey:order.firstObject];
        [order removeObjectAtIndex:0];
    }
    if (!number || number > newestCue) {
        previousCandidate = desktopExpired ? nil : currentCue;
        [self queueCompletedCue:previousCandidate];
        newestCue = MAX(newestCue, number);
        currentCue = uid;
        lines = @{@"source":[CaptionLine new], @"traditional":[CaptionLine new], @"simplified":[CaptionLine new]};
        [self presentEntry:entry];
        [self advanceReading];
    }
    [self updateHistory:uid];
}

- (void)presentEntry:(NSDictionary *)entry {
    for (NSString *field in lines)
        [lines[field] setText:stringField(entry, field) at:0 animate:NO];
    desktopExpired = NO;
    [expiry invalidate];
    expiry = nil;
    [self armExpiry];
}

- (void)armExpiry {
    if (expiry || (!currentCue && !readingCue) || desktopExpired || paused || pauseRequested) return;
    expiry = [NSTimer timerWithTimeInterval:12 target:self selector:@selector(expireDesktop:) userInfo:nil repeats:NO];
    [NSRunLoop.mainRunLoop addTimer:expiry forMode:NSRunLoopCommonModes];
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
    if (sourceFallback(item)) return @"翻譯暫不可用 · 顯示原文";
    return @"";
}

- (void)updateDesktopControls {
    BOOL remote = [self usingDeck];
    BOOL on = desktopSwitch.state == NSControlStateValueOn;
    desktopMode.selectedSegment = desktop.framed ? 1 : 0;
    desktopOptions.hidden = !on || remote;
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
    NSMutableParagraphStyle *paragraph = [NSMutableParagraphStyle new];
    paragraph.lineSpacing = 2;
    paragraph.paragraphSpacing = size >= 15 ? 4 : 1;
    NSDictionary *style = @{NSFontAttributeName:[NSFont systemFontOfSize:size weight:weight],
                            NSParagraphStyleAttributeName:paragraph, NSForegroundColorAttributeName:color};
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
    NSString *(^field)(NSString *) = ^NSString *(NSString *name) {
        return stringField(item, name);
    };
    if (showSource.state == NSControlStateValueOn || [phase isEqual:@"translation_error"] || [phase isEqual:@"translation_skipped"])
        appendLine(display, field(@"source"), fontSize * 0.81, NSColor.secondaryLabelColor, NSFontWeightRegular);
    NSColor *ink = NSColor.labelColor;
    NSInteger mode = variants.selectedSegment;
    if (mode != 1) appendLine(display, field(@"traditional"), fontSize, ink, NSFontWeightMedium);
    if (mode != 0) appendLine(display, field(@"simplified"), fontSize, ink, NSFontWeightMedium);
    NSString *note = @"";
    if ([phase isEqual:@"translation_error"]) note = @"翻譯失敗，已保留原文";
    if ([phase isEqual:@"translation_skipped"] && !stringField(item, @"message").length) note = @"未翻譯，已保留原文";
    appendLine(display, note, MAX(12, fontSize * 0.62), NSColor.systemOrangeColor, NSFontWeightRegular);
    appendLine(display, stringField(item, @"message"), MAX(12, fontSize * 0.62), NSColor.systemOrangeColor, NSFontWeightRegular);
    NSString *code = stringField(item, @"language"), *engine = stringField(item, @"recognizer");
    if (code.length && engine.length && display.length) {
        NSString *hint = [NSString stringWithFormat:@"來源語碼 %@ · 辨識模型 %@", code, engine];
        [display addAttribute:NSToolTipAttributeName value:hint range:NSMakeRange(0, display.length)];
    }
    // 段距屬於本句。加入下一句時不重寫上一段的文字、顏色或換行。
    if (display.length) appendLine(display, @" ", 11, ink, NSFontWeightRegular);
    return display;
}

- (CGFloat)topOfCharacter:(NSUInteger)index {
    NSLayoutManager *layout = transcript.layoutManager;
    if (index >= transcript.string.length) return NSHeight(transcript.bounds);
    NSRect rect = [layout lineFragmentRectForGlyphAtIndex:[layout glyphIndexForCharacterAtIndex:index] effectiveRange:NULL];
    return transcript.textContainerOrigin.y + NSMinY(rect);
}

- (void)scrollToLatest {
    [transcript.layoutManager ensureLayoutForTextContainer:transcript.textContainer];
    NSClipView *clip = scroll.contentView;
    CGFloat bottom = MAX(0, NSHeight(transcript.frame) - NSHeight(clip.bounds));
    [clip scrollToPoint:NSMakePoint(0, bottom)];
    [scroll reflectScrolledClipView:clip];
}

- (void)returnToLive:(id)sender {
    (void)sender;
    changingTranscript = YES;
    transcript.selectedRange = NSMakeRange(transcript.string.length, 0);
    readingHistory = NO;
    backToLive.hidden = YES;
    [self scrollToLatest];
    changingTranscript = NO;
}

- (void)historyPositionChanged:(NSNotification *)notification {
    NSRect viewport = scroll.contentView.bounds;
    BOOL resized = !NSEqualSizes(viewport.size, viewportSize);
    viewportSize = viewport.size;
    if (changingTranscript || !order.count) return;
    // 排版或視窗變窄時仍要貼住末行，只有讀者的捲動和選字會進入回看。
    if (resized && !readingHistory && !transcript.selectedRange.length) {
        [self returnToLive:nil];
        return;
    }
    readingHistory = transcript.selectedRange.length || NSMaxY(viewport) < NSHeight(transcript.frame) - 2;
    backToLive.hidden = !readingHistory;
}

// 按行保留已讀的共同開頭。一次編輯內由後向前替換變動的尾段，避免清空及重新打字。
static BOOL updatePhrase(NSTextStorage *storage, NSUInteger offset,
                         NSAttributedString *old, NSAttributedString *next) {
    if (!old.length) return NO;
    NSArray<NSString *> *a = [old.string componentsSeparatedByString:@"\n"];
    NSArray<NSString *> *b = [next.string componentsSeparatedByString:@"\n"];
    if (a.count != b.count) return NO;
    NSUInteger oldEnd = old.length, newEnd = next.length;
    [storage beginEditing];
    for (NSInteger i = (NSInteger)a.count - 1; i >= 0; --i) {
        NSString *first = a[i], *second = b[i];
        NSUInteger common = [first commonPrefixWithString:second options:NSLiteralSearch].length;
        NSRange lhs = NSMakeRange(oldEnd - first.length, first.length);
        NSRange rhs = NSMakeRange(newEnd - second.length, second.length);
        if (common && ![[old attributedSubstringFromRange:NSMakeRange(lhs.location, common)]
                         isEqualToAttributedString:[next attributedSubstringFromRange:NSMakeRange(rhs.location, common)]])
            common = 0;
        if (common != lhs.length || common != rhs.length) {
            NSRange change = NSMakeRange(offset + lhs.location + common, lhs.length - common);
            NSRange replacement = NSMakeRange(rhs.location + common, rhs.length - common);
            [storage replaceCharactersInRange:change withAttributedString:[next attributedSubstringFromRange:replacement]];
        }
        if (i) { oldEnd = lhs.location - 1; newEnd = rhs.location - 1; }
    }
    [storage endEditing];
    return YES;
}

- (void)updateHistory:(NSString *)changed {
    BOOL structure = ![order isEqualToArray:historyKeys ?: @[]];
    if (changed && !structure && !captions[changed]) return;
    NSPoint origin = scroll.contentView.bounds.origin;
    changingTranscript = YES;
    if (!order.count) readingHistory = NO;
    BOOL follow = !readingHistory;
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
        // 淘汰舊段落後依序插入或更新，保留其他段落及其選取範圍。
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
        if (!old || !changed || [changed isEqual:uid]) {
            NSAttributedString *block = [self historyBlock:uid];
            if ((!old || ![block isEqualToAttributedString:old]) &&
                !(changed && [changed isEqual:uid] && updatePhrase(storage, offset, old, block))) {
                [storage replaceCharactersInRange:NSMakeRange(offset, old.length) withAttributedString:block];
            }
            historyBlocks[uid] = block;
        }
        if ([anchor isEqual:uid]) anchorOffset = offset;
        offset += historyBlocks[uid].length;
    }
    if (structure) {
        historyKeys = [order copy];
        [self updateWorkspace];
    }
    [transcript.layoutManager ensureLayoutForTextContainer:transcript.textContainer];
    if (follow) {
        [self scrollToLatest];
    } else {
        if (anchorOffset != NSNotFound) origin.y = [self topOfCharacter:anchorOffset] + delta;
        [scroll.contentView scrollToPoint:origin];
        [scroll reflectScrolledClipView:scroll.contentView];
    }
    backToLive.hidden = follow;
    changingTranscript = NO;
}

- (void)changeSize:(NSSegmentedControl *)sender {
    fontSize = MIN(46, MAX(15, fontSize + (sender.selectedSegment == 1 ? 2 : -2)));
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
    for (NSString *uid in pendingSources) [self discard:uid];
    [pendingSources removeAllObjects];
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
    for (NSTask *task in startupChecks) if (task.running) [task terminate];
    [startupChecks removeAllObjects];
    if (worker) [self requestStop];
    return worker || startingChecks ? NSTerminateLater : NSTerminateNow;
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
    @autoreleasepool {
        BOOL checkOnly = argc == 2 && !strcmp(argv[1], "--check-environment");
        if (!checkOnly && argc != 1 && argc != 4) {
            fprintf(stderr, "Usage: overlay [--check-environment | PYTHON LIVE_PY PROBE]\n");
            return 64;
        }
        NSApplication *app = NSApplication.sharedApplication;
        [app setActivationPolicy:checkOnly ? NSApplicationActivationPolicyAccessory : NSApplicationActivationPolicyRegular];
        NSArray *arguments = argc == 4 ? NSProcessInfo.processInfo.arguments : packagedArguments();
        if (!arguments) {
            if (checkOnly) {
                writeEnvironmentStatus(nil, NO);
                return 1;
            }
            NSAlert *notice = [NSAlert new];
            notice.messageText = @"找不到字幕所需的工作檔";
            notice.informativeText = @"請接上建置時使用的工作碟，並確認本機 Python 環境仍在原位置。";
            [notice runModal];
            return 1;
        }
        __attribute__((objc_precise_lifetime)) CaptionOverlay *delegate =
            [[CaptionOverlay alloc] initWithArguments:arguments];
        delegate.environmentCheckOnly = checkOnly;
        app.delegate = delegate;
        [app run];
    }
    return 0;
}
