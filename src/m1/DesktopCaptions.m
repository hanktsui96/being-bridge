#import "DesktopCaptions.h"

static const CGFloat insetX = 22, insetY = 12;
static CGFloat lineHeight(CGFloat size) { return ceil(size * 1.42); }
static CGFloat slotFont(BOOL original, NSUInteger slot, CGFloat size) { return original && !slot ? size * .84 : size; }
static NSUInteger rowsPerSlot(NSUInteger lanes) { return lanes == 1 ? 2 : 1; }
static NSUInteger liveRows(BOOL original, NSUInteger slot, NSUInteger lanes) {
    if (original && slot == 0) return 1;
    return rowsPerSlot(lanes - (original ? 1 : 0));
}

@interface CaptionCanvas : NSView
@property (nonatomic, weak) DesktopCaptions *owner;
@property (nonatomic, copy) NSArray<CaptionLine *> *lines;
@property (nonatomic, copy) NSArray<CaptionLine *> *previous;
@property (nonatomic) CGFloat size;
@property (nonatomic) BOOL original;
@end

@implementation CaptionCanvas {
    NSPoint _dragPoint, _dragOrigin;
}
- (BOOL)isFlipped { return YES; }
- (BOOL)acceptsFirstMouse:(NSEvent *)event { (void)event; return YES; }
- (BOOL)mouseDownCanMoveWindow { return NO; }
- (void)mouseDown:(NSEvent *)event {
    _dragPoint = [self.window convertPointToScreen:event.locationInWindow];
    _dragOrigin = self.window.frame.origin;
}
- (void)mouseDragged:(NSEvent *)event {
    if (!self.owner.positioning) return;
    NSPoint p = [self.window convertPointToScreen:event.locationInWindow];
    [self.window setFrameOrigin:NSMakePoint(_dragOrigin.x + p.x - _dragPoint.x, _dragOrigin.y + p.y - _dragPoint.y)];
}
- (void)mouseUp:(NSEvent *)event {
    (void)event;
    if (!self.owner.positioning) return;
    self.owner.positioning = NO;
    if (self.owner.didPosition) self.owner.didPosition();
}
- (NSString *)accessibilityValue {
    NSMutableArray *reading = [NSMutableArray new];
    for (CaptionLine *line in self.previous) if (line.visibleText.length) [reading addObject:line.visibleText];
    [reading addObjectsFromArray:[self.lines valueForKey:@"visibleText"] ?: @[]];
    return [reading componentsJoinedByString:@"\n"];
}

// 各語言預留固定行數。原生字形排列保留組合文字、斷詞與從右至左的書寫方向。
- (void)drawLine:(CaptionLine *)line inSlot:(NSRect)slot size:(CGFloat)size rows:(NSUInteger)rows previous:(BOOL)previous {
    NSString *text = line.visibleText;
    if (!text.length) return;
    NSMutableParagraphStyle *style = [NSMutableParagraphStyle new];
    style.minimumLineHeight = style.maximumLineHeight = lineHeight(size);
    style.lineBreakMode = NSLineBreakByWordWrapping;
    NSShadow *shadow = [NSShadow new];
    shadow.shadowColor = [NSColor colorWithWhite:0 alpha:.92];
    shadow.shadowBlurRadius = 3;
    shadow.shadowOffset = NSMakeSize(0, -1);
    NSColor *ink = [NSColor colorWithWhite:(line.provisional || previous) ? .88 : 1 alpha:1];
    NSDictionary *attributes = @{NSFontAttributeName:[NSFont systemFontOfSize:size weight:NSFontWeightSemibold],
        NSForegroundColorAttributeName:ink, NSStrokeColorAttributeName:[NSColor colorWithWhite:.04 alpha:.94],
        NSStrokeWidthAttributeName:@(6), NSShadowAttributeName:shadow, NSParagraphStyleAttributeName:style};
    NSTextStorage *storage = [[NSTextStorage alloc] initWithString:text attributes:attributes];
    CGFloat fade = (NSProcessInfo.processInfo.systemUptime - line.lastReveal) / .09;
    if (fade < 1 && line.newestRange.length)
        [storage addAttribute:NSForegroundColorAttributeName value:[ink colorWithAlphaComponent:.65 + .35 * MAX(0, fade)]
                        range:line.newestRange];
    NSLayoutManager *layout = [NSLayoutManager new];
    NSTextContainer *container = [[NSTextContainer alloc] initWithSize:NSMakeSize(slot.size.width, CGFLOAT_MAX)];
    container.lineFragmentPadding = 0;
    [layout addTextContainer:container];
    [storage addLayoutManager:layout];
    NSRange glyphs = [layout glyphRangeForTextContainer:container];
    if (!glyphs.length) return;
    // 保留最後兩行時，剛換行的幾個字仍接在上一行之後。
    NSUInteger firstGlyph = NSMaxRange(glyphs), count = 0;
    NSRect firstRect = NSZeroRect;
    while (firstGlyph > glyphs.location && count < rows) {
        NSRange fragment;
        firstRect = [layout lineFragmentRectForGlyphAtIndex:firstGlyph - 1 effectiveRange:&fragment];
        firstGlyph = fragment.location;
        count++;
    }
    [NSGraphicsContext saveGraphicsState];
    NSRectClip(NSInsetRect(slot, -3, -2));
    NSRange page = NSMakeRange(firstGlyph, NSMaxRange(glyphs) - firstGlyph);
    CGFloat pad = previous ? (rows - count) * lineHeight(size) : 0;
    NSPoint origin = NSMakePoint(NSMinX(slot), NSMinY(slot) - NSMinY(firstRect) + pad);
    [layout drawGlyphsForGlyphRange:page atPoint:origin];
    // 外描邊後再畫字面，避免黑色筆畫在小字級吞掉漢字的橫線。
    [storage removeAttribute:NSStrokeWidthAttributeName range:NSMakeRange(0, text.length)];
    [storage removeAttribute:NSShadowAttributeName range:NSMakeRange(0, text.length)];
    [layout drawGlyphsForGlyphRange:page atPoint:origin];
    [NSGraphicsContext restoreGraphicsState];
}

- (void)drawRect:(NSRect)dirty {
    // 半透明視窗在改字或清空後必須擦掉上一幀的墨跡。
    [NSColor.clearColor setFill];
    NSRectFillUsingOperation(dirty, NSCompositingOperationCopy);
    if (self.owner.positioning) {
        NSBezierPath *box = [NSBezierPath bezierPathWithRoundedRect:NSInsetRect(self.bounds, 2, 2) xRadius:12 yRadius:12];
        [[NSColor colorWithWhite:.08 alpha:.70] setFill]; [box fill];
        [[NSColor colorWithWhite:1 alpha:.8] setStroke]; [box stroke];
        [@"拖曳字幕，放開即固定" drawAtPoint:NSMakePoint(insetX, NSHeight(self.bounds) - 23)
                 withAttributes:@{NSFontAttributeName:[NSFont systemFontOfSize:12 weight:NSFontWeightMedium],
                                  NSForegroundColorAttributeName:NSColor.whiteColor}];
    }
    CGFloat top = insetY;
    CGFloat priorSize = round(self.size * .84);
    NSUInteger priorRows = rowsPerSlot(self.previous.count);
    for (CaptionLine *line in self.previous) {
        NSRect slot = NSMakeRect(insetX, top, NSWidth(self.bounds) - 2 * insetX, priorRows * lineHeight(priorSize));
        [self drawLine:line inSlot:slot size:priorSize rows:priorRows previous:YES];
        top = NSMaxY(slot) + 3;
    }
    for (NSUInteger i = 0; i < self.lines.count; i++) {
        CGFloat size = slotFont(self.original, i, self.size);
        NSUInteger rows = liveRows(self.original, i, self.lines.count);
        NSRect slot = NSMakeRect(insetX, top, NSWidth(self.bounds) - 2 * insetX, rows * lineHeight(size));
        [self drawLine:self.lines[i] inSlot:slot size:size rows:rows previous:NO];
        top = NSMaxY(slot) + 3;
    }
}
@end

@implementation DesktopCaptions {
    CaptionCanvas *_canvas;
    BOOL _placed;
}

- (instancetype)init {
    if (!(self = [super init])) return nil;
    _panel = [[NSPanel alloc] initWithContentRect:NSMakeRect(0, 0, 800, 138)
        styleMask:NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel backing:NSBackingStoreBuffered defer:NO];
    _panel.title = @"Being Bridge · 桌面字幕";
    _panel.opaque = NO;
    _panel.backgroundColor = NSColor.clearColor;
    _panel.hasShadow = NO;
    _panel.hidesOnDeactivate = NO;
    _panel.ignoresMouseEvents = YES;
    _panel.level = NSStatusWindowLevel;
    _panel.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary |
                                NSWindowCollectionBehaviorCanJoinAllApplications | NSWindowCollectionBehaviorIgnoresCycle;
    _canvas = [CaptionCanvas new];
    _canvas.owner = self;
    _canvas.size = 23;
    _canvas.accessibilityElement = YES;
    _canvas.accessibilityRole = NSAccessibilityStaticTextRole;
    _canvas.accessibilityLabel = @"影片字幕";
    _panel.contentView = _canvas;
    [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(screensChanged:)
        name:NSApplicationDidChangeScreenParametersNotification object:nil];
    return self;
}

- (void)fitOnScreen:(NSScreen *)screen {
    if (!screen) return;
    NSRect available = screen.visibleFrame;
    CGFloat width = MIN(980, floor(NSWidth(available) * .84));
    CGFloat height = 2 * insetY;
    height += _canvas.previous.count * (rowsPerSlot(_canvas.previous.count) * lineHeight(round(_canvas.size * .84)) + 3);
    for (NSUInteger i = 0; i < MAX(1UL, _canvas.lines.count); i++)
        height += liveRows(_canvas.original, i, _canvas.lines.count) * lineHeight(slotFont(_canvas.original, i, _canvas.size)) + 3;
    NSPoint origin = _panel.frame.origin;
    if (!_placed) {
        origin = NSMakePoint(round(NSMidX(available) - width / 2), round(NSMinY(available) + NSHeight(available) * .09));
        NSString *saved = [NSUserDefaults.standardUserDefaults stringForKey:@"DesktopCaptionOrigin"];
        if (saved.length) {
            NSPoint p = NSPointFromString(saved);
            for (NSScreen *candidate in NSScreen.screens) {
                if (NSPointInRect(p, candidate.visibleFrame)) {
                    available = candidate.visibleFrame;
                    width = MIN(980, floor(NSWidth(available) * .84));
                    origin = p;
                    break;
                }
            }
        }
        _placed = YES;
    }
    origin.x = MIN(MAX(NSMinX(available), origin.x), NSMaxX(available) - width);
    origin.y = MIN(MAX(NSMinY(available), origin.y), NSMaxY(available) - height);
    NSRect frame = NSMakeRect(origin.x, origin.y, width, height);
    if (!NSEqualRects(_panel.frame, frame)) [_panel setFrame:frame display:YES];
}

- (void)screensChanged:(NSNotification *)notification {
    (void)notification;
    if (_placed) [self fitOnScreen:_panel.screen ?: NSScreen.mainScreen];
}
- (void)showOnScreen:(NSScreen *)screen {
    [self fitOnScreen:(_placed ? _panel.screen : screen) ?: NSScreen.mainScreen];
    [_panel orderFrontRegardless];
}
- (void)hide {
    self.positioning = NO;
    [_panel orderOut:nil];
}
- (void)setPositioning:(BOOL)positioning {
    if (_positioning == positioning) return;
    _positioning = positioning;
    _panel.ignoresMouseEvents = !positioning;
    if (!positioning) {
        [self fitOnScreen:_panel.screen ?: NSScreen.mainScreen];
        [NSUserDefaults.standardUserDefaults setObject:NSStringFromPoint(_panel.frame.origin) forKey:@"DesktopCaptionOrigin"];
    }
    _canvas.needsDisplay = YES;
}
- (void)displayLines:(NSArray<CaptionLine *> *)lines showOriginal:(BOOL)original size:(CGFloat)size {
    [self displayLines:lines previous:@[] showOriginal:original size:size];
}
- (void)displayLines:(NSArray<CaptionLine *> *)lines previous:(NSArray<CaptionLine *> *)previous
        showOriginal:(BOOL)original size:(CGFloat)size {
    size = round(size * 1.2);
    BOOL resized = lines.count != _canvas.lines.count || previous.count != _canvas.previous.count ||
                   original != _canvas.original || size != _canvas.size;
    _canvas.lines = lines;
    _canvas.previous = previous;
    _canvas.original = original;
    _canvas.size = size;
    if (resized && _placed) [self fitOnScreen:_panel.screen ?: NSScreen.mainScreen];
    _canvas.needsDisplay = YES;
}
@end
