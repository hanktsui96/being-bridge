#import "CaptionWorkspace.h"
#import <QuartzCore/QuartzCore.h>

NSImage *BridgeSymbol(NSString *name, CGFloat points, NSFontWeight weight) {
    NSImage *symbol = [NSImage imageWithSystemSymbolName:name accessibilityDescription:nil];
    return [symbol imageWithSymbolConfiguration:[NSImageSymbolConfiguration configurationWithPointSize:points weight:weight]];
}

NSBox *BridgeRule(BOOL vertical) {
    NSBox *line = [NSBox new];
    line.boxType = NSBoxSeparator;
    if (vertical) [line.heightAnchor constraintEqualToConstant:17].active = YES;
    return line;
}

NSStackView *BridgeRow(NSArray<NSView *> *views, CGFloat spacing) {
    NSStackView *stack = [NSStackView stackViewWithViews:views];
    stack.orientation = NSUserInterfaceLayoutOrientationHorizontal;
    stack.alignment = NSLayoutAttributeCenterY;
    stack.spacing = spacing;
    return stack;
}

static NSTextField *label(NSString *title, CGFloat size, NSFontWeight weight) {
    NSTextField *text = [NSTextField labelWithString:title];
    text.font = [NSFont systemFontOfSize:size weight:weight];
    return text;
}

static void pinWidth(NSView *view, NSView *parent, CGFloat inset) {
    view.translatesAutoresizingMaskIntoConstraints = NO;
    [parent addSubview:view];
    [view.leadingAnchor constraintEqualToAnchor:parent.leadingAnchor constant:inset].active = YES;
    [view.trailingAnchor constraintEqualToAnchor:parent.trailingAnchor constant:-inset].active = YES;
}

NSSwitch *BridgeSwitch(NSString *title, id target, SEL action) {
    NSSwitch *control = [NSSwitch new];
    control.controlSize = NSControlSizeSmall;
    control.accessibilityLabel = title;
    control.target = target;
    control.action = action;
    return control;
}

NSPopover *BridgePreferences(NSPopUpButton *models, NSSwitch *verify, NSSwitch *mute,
                             NSSwitch *original, NSSwitch *previous) {
    NSViewController *controller = [NSViewController new];
    NSView *content = [NSView new];
    controller.view = content;
    [content.widthAnchor constraintEqualToConstant:302].active = YES;
    NSStackView *form = [NSStackView new];
    form.orientation = NSUserInterfaceLayoutOrientationVertical;
    form.alignment = NSLayoutAttributeLeading;
    form.spacing = 8;
    pinWidth(form, content, 20);
    [form.topAnchor constraintEqualToAnchor:content.topAnchor constant:18].active = YES;
    [form.bottomAnchor constraintEqualToAnchor:content.bottomAnchor constant:-18].active = YES;
    NSArray *controls = @[models, verify, mute, original, previous];
    NSArray *titles = @[@"語音模型", @"自動複核與修正", @"靜音原聲", @"顯示原文", @"保留上句"];
    NSArray *icons = @[@"waveform", @"checkmark.bubble", @"speaker.slash", @"text.alignleft", @"text.line.first.and.arrowtriangle.forward"];
    for (NSUInteger i = 0; i < controls.count; ++i) {
        if (!i || i == 3) {
            if (i) {
                NSBox *rule = BridgeRule(NO);
                [form addArrangedSubview:rule];
                [rule.widthAnchor constraintEqualToAnchor:form.widthAnchor].active = YES;
                [form setCustomSpacing:14 afterView:rule];
            }
            NSTextField *heading = label(i ? @"字幕顯示" : @"聲音與辨識", 13, NSFontWeightSemibold);
            heading.textColor = NSColor.secondaryLabelColor;
            [form addArrangedSubview:heading];
        }
        NSImageView *glyph = [NSImageView imageViewWithImage:BridgeSymbol(icons[i], 14, NSFontWeightRegular)];
        [glyph.widthAnchor constraintEqualToConstant:21].active = YES;
        glyph.contentTintColor = NSColor.secondaryLabelColor;
        NSControl *option = controls[i];
        NSStackView *line = BridgeRow(@[glyph, label(titles[i], 14, NSFontWeightRegular), [NSView new], option], 8);
        line.toolTip = option.toolTip;
        [form addArrangedSubview:line];
        [line.widthAnchor constraintEqualToAnchor:form.widthAnchor].active = YES;
        [line.heightAnchor constraintGreaterThanOrEqualToConstant:28].active = YES;
    }
    NSPopover *popover = [NSPopover new];
    popover.behavior = NSPopoverBehaviorTransient;
    popover.contentViewController = controller;
    popover.contentSize = content.fittingSize;
    return popover;
}

// 橋形聲波只在沒有字幕時出現。靜態曲線不讀取音訊，也不模擬音量計。
@interface BridgeWave : NSView
@end

@implementation BridgeWave
- (NSSize)intrinsicContentSize { return NSMakeSize(342, 108); }
- (void)drawRect:(NSRect)dirty {
    (void)dirty;
    CGFloat w = NSWidth(self.bounds), h = NSHeight(self.bounds);
    if (w <= 0 || h < 8) return;
    BOOL dark = [[self.effectiveAppearance bestMatchFromAppearancesWithNames:
        @[NSAppearanceNameAqua, NSAppearanceNameDarkAqua]] isEqual:NSAppearanceNameDarkAqua];
    NSColor *mint = [NSColor colorWithSRGBRed:.04 green:dark ? .99 : .75 blue:dark ? .84 : .68 alpha:1];
    NSColor *sky = [NSColor colorWithSRGBRed:.08 green:dark ? .83 : .65 blue:1 alpha:1];
    NSColor *blue = [NSColor colorWithSRGBRed:dark ? .28 : .16 green:dark ? .52 : .37 blue:1 alpha:1];
    NSColor *violet = [NSColor colorWithSRGBRed:.68 green:.38 blue:1 alpha:1];
    NSGradient *spectrum = [[NSGradient alloc] initWithColors:@[[mint colorWithAlphaComponent:0],
        mint, sky, blue, violet, [violet colorWithAlphaComponent:0]]];
    NSGradient *halo = [[NSGradient alloc] initWithStartingColor:[sky colorWithAlphaComponent:dark ? .15 : .07]
                                                    endingColor:[blue colorWithAlphaComponent:0]];
    [NSGraphicsContext saveGraphicsState];
    NSAffineTransform *aspect = [NSAffineTransform transform];
    [aspect scaleXBy:w / h yBy:1];
    [aspect concat];
    NSPoint center = NSMakePoint(h / 2, h / 2);
    [halo drawFromCenter:center radius:0 toCenter:center radius:h / 2 options:0];
    [NSGraphicsContext restoreGraphicsState];
    // 兩條帶狀曲線交會於橋拱下方，邊緣保留一條較亮的輪廓。
    CGContextRef gc = NSGraphicsContext.currentContext.CGContext;
    for (int band = 0; band < 2; ++band) {
        CGContextSaveGState(gc);
        if (dark) CGContextSetBlendMode(gc, kCGBlendModeScreen);
        CGContextBeginTransparencyLayer(gc, NULL);
        for (int i = 0; i <= 32; ++i) {
            double t = i / 32.;
            NSBezierPath *line = [NSBezierPath bezierPath];
            for (int step = 0; step <= 240; step++) {
                double x = step / 240., u = x - .5;
                double envelope = pow(sin(M_PI * x), 2.5);
                double y = band ? .41 * cos(14 * u + 1.55 * t - .3) : -.33 * cos(17 * u + 1.9 * t - 1.3);
                NSPoint point = NSMakePoint(w * x, h * (.49 + envelope * y * (1 - t * .42)));
                if (step) [line lineToPoint:point]; else [line moveToPoint:point];
            }
            line.lineWidth = !i ? 1.8 : 1.15;
            [[NSColor colorWithWhite:1 alpha:!i ? .99 : .09 + .76 * pow(1 - t, 3)] setStroke];
            [line stroke];
        }
        CGContextSetBlendMode(gc, kCGBlendModeSourceIn);
        [spectrum drawInRect:self.bounds angle:0];
        CGContextEndTransparencyLayer(gc);
        CGContextRestoreGState(gc);
    }
}
@end

@implementation CaptionWorkspace {
    NSScrollView *_scroll;
    NSTextField *_title, *_status, *_counter;
    NSImageView *_indicator;
    NSStackView *_empty, *_foot;
    NSLayoutConstraint *_idle, *_live;
    BridgeWave *_wave;
}

- (instancetype)initWithScroll:(NSScrollView *)scroll status:(NSTextField *)status
                       routing:(NSStackView *)routing sourcePicker:(NSStackView *)picker returnButton:(NSButton *)button {
    if (!(self = [super initWithFrame:NSZeroRect])) return nil;
    _scroll = scroll;
    _status = status;
    self.wantsLayer = YES;
    self.layer.cornerRadius = 19;
    self.layer.cornerCurve = kCACornerCurveContinuous;
    self.layer.masksToBounds = YES;
    [self refreshColors];
    [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(refreshContrast:)
        name:NSSystemColorsDidChangeNotification object:nil];
    NSStackView *header = [NSStackView stackViewWithViews:@[routing, picker]];
    header.orientation = NSUserInterfaceLayoutOrientationVertical;
    header.alignment = NSLayoutAttributeLeading;
    header.spacing = 10;
    pinWidth(header, self, 17);
    [routing.widthAnchor constraintEqualToAnchor:header.widthAnchor].active = YES;
    [picker.widthAnchor constraintEqualToAnchor:header.widthAnchor].active = YES;
    [routing.heightAnchor constraintGreaterThanOrEqualToConstant:30].active = YES;
    NSBox *rule = BridgeRule(NO);
    pinWidth(rule, self, 20);

    _wave = [BridgeWave new];
    [_wave setContentCompressionResistancePriority:100 forOrientation:NSLayoutConstraintOrientationVertical];
    _title = label(@"即時雙語字幕", 23, NSFontWeightSemibold);
    _empty = [NSStackView stackViewWithViews:@[_wave, _title]];
    _empty.orientation = NSUserInterfaceLayoutOrientationVertical;
    _empty.alignment = NSLayoutAttributeCenterX;
    _empty.spacing = 7;
    pinWidth(_empty, self, 14);
    _indicator = [NSImageView new];
    _counter = label(@"", 12, NSFontWeightMedium);
    _counter.textColor = NSColor.secondaryLabelColor;
    [status setContentHuggingPriority:100 forOrientation:NSLayoutConstraintOrientationHorizontal];
    _foot = BridgeRow(@[_indicator, status, _counter, button], 10);
    // 在回看與即時切換時，狀態列維持同樣高度，避免擠動文字。
    [_foot.heightAnchor constraintGreaterThanOrEqualToConstant:24].active = YES;
    pinWidth(_foot, self, 23);
    pinWidth(scroll, self, 4);
    NSLayoutGuide *area = [NSLayoutGuide new];
    [self addLayoutGuide:area];
    _idle = [_foot.topAnchor constraintEqualToAnchor:_empty.bottomAnchor constant:7];
    _live = [_foot.bottomAnchor constraintEqualToAnchor:self.bottomAnchor constant:-14];
    [NSLayoutConstraint activateConstraints:@[
        [header.topAnchor constraintEqualToAnchor:self.topAnchor constant:12],
        [rule.topAnchor constraintEqualToAnchor:header.bottomAnchor constant:11],
        [area.topAnchor constraintEqualToAnchor:rule.bottomAnchor],
        [area.bottomAnchor constraintEqualToAnchor:self.bottomAnchor],
        [area.leadingAnchor constraintEqualToAnchor:self.leadingAnchor],
        [area.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
        [_empty.centerYAnchor constraintEqualToAnchor:area.centerYAnchor constant:-15],
        [_empty.topAnchor constraintGreaterThanOrEqualToAnchor:rule.bottomAnchor constant:4],
        [_foot.bottomAnchor constraintLessThanOrEqualToAnchor:self.bottomAnchor constant:-8],
        [scroll.topAnchor constraintEqualToAnchor:rule.bottomAnchor constant:3],
        [scroll.bottomAnchor constraintEqualToAnchor:_foot.topAnchor constant:-6],
    ]];
    [self showCount:0 listening:NO paused:NO ready:NO error:NO];
    return self;
}

- (void)refreshColors {
    BOOL dark = [[self.effectiveAppearance bestMatchFromAppearancesWithNames:
        @[NSAppearanceNameAqua, NSAppearanceNameDarkAqua]] isEqual:NSAppearanceNameDarkAqua];
    BOOL contrast = NSWorkspace.sharedWorkspace.accessibilityDisplayShouldIncreaseContrast;
    self.layer.backgroundColor = (dark ? [NSColor colorWithSRGBRed:.098 green:.105 blue:.125 alpha:1] :
                                          NSColor.whiteColor).CGColor;
    self.layer.borderWidth = contrast ? 1 : .75;
    self.layer.borderColor = [NSColor colorWithWhite:dark ? 1 : 0 alpha:contrast ? .36 : .095].CGColor;
}

- (void)refreshContrast:(NSNotification *)notification {
    (void)notification;
    [self refreshColors];
}

- (void)viewDidChangeEffectiveAppearance {
    [super viewDidChangeEffectiveAppearance];
    [self refreshColors];
    _wave.needsDisplay = YES;
}

- (void)showCount:(NSUInteger)count listening:(BOOL)listening paused:(BOOL)paused
            ready:(BOOL)ready error:(BOOL)error {
    BOOL idle = !count;
    _scroll.hidden = idle;
    _empty.hidden = !idle;
    _indicator.hidden = _counter.hidden = idle;
    if (idle) { _live.active = NO; _idle.active = YES; }
    else { _idle.active = NO; _live.active = YES; }
    _counter.stringValue = [NSString stringWithFormat:@"%lu 段", count];
    _status.alignment = idle ? NSTextAlignmentCenter : NSTextAlignmentLeft;
    _status.font = [NSFont systemFontOfSize:idle ? 14 : 12];
    _status.textColor = error ? NSColor.systemOrangeColor : NSColor.secondaryLabelColor;
    _title.stringValue = error ? @"擷取中斷" : paused ? @"已暫停" :
        listening ? (ready ? (idle ? @"正在聆聽，邊聽邊譯" : @"正在聆聽") : @"正在準備") : @"即時雙語字幕";
    _indicator.image = BridgeSymbol(error ? @"exclamationmark.triangle.fill" :
                                   paused ? @"pause.circle.fill" : @"circle.fill", error || paused ? 12 : 8, NSFontWeightRegular);
    _indicator.contentTintColor = error || paused ? NSColor.systemOrangeColor :
        listening && ready ? NSColor.systemGreenColor : NSColor.tertiaryLabelColor;
}
@end
