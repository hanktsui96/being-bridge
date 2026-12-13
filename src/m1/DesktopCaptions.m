#import "DesktopCaptions.h"

static const CGFloat insetX = 22, insetY = 12;
static CGFloat lineHeight(CGFloat size) { return ceil(size * 1.42); }
static CGFloat slotFont(BOOL original, NSUInteger slot, CGFloat size) { return original && !slot ? size * .84 : size; }
static const NSUInteger captionRows = 2;

static CGFloat baseWidth(NSRect available) { return MIN(980, floor(NSWidth(available) * .84)); }

@interface DesktopCaptions ()
- (void)resizeFromFrame:(NSRect)frame byFactor:(CGFloat)factor;
- (void)finishAdjustment;
@end

@interface CaptionCanvas : NSView
@property (nonatomic, weak) DesktopCaptions *owner;
@property (nonatomic, copy) NSArray<CaptionLine *> *lines;
@property (nonatomic, copy) NSArray<CaptionLine *> *previous;
@property (nonatomic) CGFloat size;
@property (nonatomic) CGFloat scale;
@property (nonatomic) BOOL original;
@end

@implementation CaptionCanvas {
    NSPoint _dragPoint;
    NSRect _dragFrame;
    BOOL _resizing, _didDrag;
}
- (BOOL)isFlipped { return YES; }
- (BOOL)acceptsFirstMouse:(NSEvent *)event { (void)event; return YES; }
- (BOOL)mouseDownCanMoveWindow { return NO; }
- (NSRect)resizeGrip {
    return NSMakeRect(NSMaxX(self.bounds) - 28, NSMaxY(self.bounds) - 28, 28, 28);
}
- (void)resetCursorRects {
    [super resetCursorRects];
    if (!self.owner.framed) return;
    NSRect body, bottom;
    NSDivideRect(self.bounds, &bottom, &body, 28, NSMaxYEdge);
    [self addCursorRect:body cursor:NSCursor.openHandCursor];
    bottom.size.width = MAX(0, NSWidth(bottom) - 28);
    [self addCursorRect:bottom cursor:NSCursor.openHandCursor];
    NSCursor *resize = NSCursor.crosshairCursor;
    if (@available(macOS 15.0, *))
        resize = [NSCursor frameResizeCursorFromPosition:NSCursorFrameResizePositionBottomRight
                                            inDirections:NSCursorFrameResizeDirectionsAll];
    [self addCursorRect:self.resizeGrip cursor:resize];
}
- (void)mouseDown:(NSEvent *)event {
    _dragPoint = [self.window convertPointToScreen:event.locationInWindow];
    _dragFrame = self.window.frame;
    _resizing = self.owner.framed && NSPointInRect([self convertPoint:event.locationInWindow fromView:nil], self.resizeGrip);
    _didDrag = NO;
}
- (void)mouseDragged:(NSEvent *)event {
    if (!self.owner.framed && !self.owner.positioning) return;
    NSPoint p = [self.window convertPointToScreen:event.locationInWindow];
    CGFloat dx = p.x - _dragPoint.x, dy = p.y - _dragPoint.y;
    _didDrag = YES;
    if (_resizing) {
        CGFloat dw = dx / NSWidth(_dragFrame), dh = -dy / NSHeight(_dragFrame);
        [self.owner resizeFromFrame:_dragFrame byFactor:1 + (fabs(dw) >= fabs(dh) ? dw : dh)];
    } else {
        [self.window setFrameOrigin:NSMakePoint(NSMinX(_dragFrame) + dx, NSMinY(_dragFrame) + dy)];
    }
}
- (void)mouseUp:(NSEvent *)event {
    (void)event;
    if (self.owner.positioning) {
        self.owner.positioning = NO;
        if (self.owner.didPosition) self.owner.didPosition();
    } else if (self.owner.framed && _didDrag) {
        [self.owner finishAdjustment];
    }
}
- (NSString *)accessibilityValue {
    NSMutableArray *reading = [NSMutableArray new];
    for (CaptionLine *line in self.previous) if (line.visibleText.length) [reading addObject:line.visibleText];
    [reading addObjectsFromArray:[self.lines valueForKey:@"visibleText"] ?: @[]];
    if (self.owner.notice.length) [reading addObject:self.owner.notice];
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
        NSStrokeWidthAttributeName:@(6), NSShadowAttributeName:shadow, NSParagraphStyleAttributeName:[style copy]};
    NSTextStorage *storage = [[NSTextStorage alloc] initWithString:text attributes:attributes];
    NSLayoutManager *layout = [NSLayoutManager new];
    NSTextContainer *container = [[NSTextContainer alloc] initWithSize:NSMakeSize(slot.size.width, CGFLOAT_MAX)];
    container.lineFragmentPadding = 0;
    [layout addTextContainer:container];
    [storage addLayoutManager:layout];
    NSRange glyphs = [layout glyphRangeForTextContainer:container];
    if (!glyphs.length) return;
    // 長句先在固定欄位內重新排版，避免整句出現時只讀得到後半段。
    CGFloat minimumSize = MAX(12, round(self.size * (previous ? .55 : .60)));
    while (size > minimumSize && NSHeight([layout usedRectForTextContainer:container]) > NSHeight(slot) + .5) {
        size = MAX(minimumSize, floor(size * .90));
        style.minimumLineHeight = style.maximumLineHeight = lineHeight(size);
        [storage addAttributes:@{NSFontAttributeName:[NSFont systemFontOfSize:size weight:NSFontWeightSemibold],
                                 NSParagraphStyleAttributeName:[style copy]} range:NSMakeRange(0, text.length)];
        glyphs = [layout glyphRangeForTextContainer:container];
    }
    rows = MAX(rows, (NSUInteger)floor(NSHeight(slot) / lineHeight(size)));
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

- (CGFloat)layoutHeight {
    CGFloat height = 2 * insetY + (self.owner.notice.length ? 28 : 0);
    height += self.previous.count * (captionRows * lineHeight(round(self.size * .84)) + 3);
    for (NSUInteger i = 0; i < self.lines.count; i++)
        height += captionRows * lineHeight(slotFont(self.original, i, self.size)) + 3;
    return height;
}

- (void)drawRect:(NSRect)dirty {
    // 半透明視窗在改字或清空後必須擦掉上一幀的墨跡。
    [NSColor.clearColor setFill];
    NSRectFillUsingOperation(dirty, NSCompositingOperationCopy);
    if (self.owner.positioning || self.owner.framed) {
        NSBezierPath *box = [NSBezierPath bezierPathWithRoundedRect:NSInsetRect(self.bounds, 2, 2) xRadius:18 yRadius:18];
        BOOL highContrast = NSWorkspace.sharedWorkspace.accessibilityDisplayShouldIncreaseContrast;
        CGFloat opacity = self.owner.positioning ? .72 : (highContrast ? .58 : .24);
        NSColor *tint = [NSColor colorWithSRGBRed:.035 green:.05 blue:.09 alpha:opacity];
        NSGradient *shade = [[NSGradient alloc] initWithStartingColor:tint
            endingColor:[tint colorWithAlphaComponent:opacity + .11]];
        [shade drawInBezierPath:box angle:90];
        [[NSColor colorWithWhite:1 alpha:highContrast ? .7 : .32] setStroke];
        [box stroke];
        if (self.owner.framed) {
            NSRect grip = NSMakeRect(NSMidX(self.bounds) - 15, 7, 30, 3);
            [[NSColor colorWithWhite:1 alpha:.43] setFill];
            [[NSBezierPath bezierPathWithRoundedRect:grip xRadius:1.5 yRadius:1.5] fill];
        }
    }
    if (self.owner.framed) {
        NSPoint corner = NSMakePoint(NSMaxX(self.bounds) - 9, NSMaxY(self.bounds) - 9);
        NSBezierPath *grip = [NSBezierPath bezierPath];
        for (CGFloat length = 5; length <= 11; length += 6) {
            [grip moveToPoint:NSMakePoint(corner.x - length, corner.y)];
            [grip lineToPoint:NSMakePoint(corner.x, corner.y - length)];
        }
        grip.lineWidth = 1.6;
        grip.lineCapStyle = NSLineCapStyleRound;
        [[NSColor colorWithWhite:1 alpha:.9] setStroke]; [grip stroke];
    } else if (self.owner.positioning) {
        [@"拖曳字幕，放開即固定" drawAtPoint:NSMakePoint(insetX, NSHeight(self.bounds) - 23)
                 withAttributes:@{NSFontAttributeName:[NSFont systemFontOfSize:12 weight:NSFontWeightMedium],
                                  NSForegroundColorAttributeName:NSColor.whiteColor}];
    }
    // 在同一套文字座標中排版，再以視窗比例繪製字形、描邊及行距。
    [NSGraphicsContext saveGraphicsState];
    NSAffineTransform *zoom = [NSAffineTransform transform];
    [zoom scaleBy:self.scale];
    [zoom concat];
    CGFloat textWidth = NSWidth(self.bounds) / self.scale - 2 * insetX;
    CGFloat top = insetY;
    if (self.owner.notice.length) {
        NSDictionary *attributes = @{NSFontAttributeName:[NSFont systemFontOfSize:14 weight:NSFontWeightSemibold],
                                      NSForegroundColorAttributeName:[NSColor colorWithRed:1 green:.83 blue:.50 alpha:1]};
        NSString *notice = self.owner.notice;
        CGFloat width = MIN(textWidth, ceil([notice sizeWithAttributes:attributes].width) + 20);
        NSRect badge = NSMakeRect(insetX, top, width, 24);
        [[NSColor colorWithWhite:.07 alpha:.90] setFill];
        [[NSBezierPath bezierPathWithRoundedRect:badge xRadius:12 yRadius:12] fill];
        [notice drawInRect:NSInsetRect(badge, 10, 2) withAttributes:attributes];
        top += 28;
    }
    CGFloat priorSize = round(self.size * .84);
    NSUInteger priorRows = captionRows;
    for (CaptionLine *line in self.previous) {
        NSRect slot = NSMakeRect(insetX, top, textWidth, priorRows * lineHeight(priorSize));
        [self drawLine:line inSlot:slot size:priorSize rows:priorRows previous:YES];
        top = NSMaxY(slot) + 3;
    }
    for (NSUInteger i = 0; i < self.lines.count; i++) {
        CGFloat size = slotFont(self.original, i, self.size);
        NSUInteger rows = captionRows;
        NSRect slot = NSMakeRect(insetX, top, textWidth, rows * lineHeight(size));
        [self drawLine:self.lines[i] inSlot:slot size:size rows:rows previous:NO];
        top = NSMaxY(slot) + 3;
    }
    [NSGraphicsContext restoreGraphicsState];
}
@end

@implementation DesktopCaptions {
    CaptionCanvas *_canvas;
    CGFloat _preferredScale;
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
    NSUserDefaults *defaults = NSUserDefaults.standardUserDefaults;
    _framed = [defaults boolForKey:@"DesktopCaptionFramed"];
    _preferredScale = [defaults doubleForKey:@"DesktopCaptionScale"];
    if (!isfinite(_preferredScale) || _preferredScale <= 0) _preferredScale = 1;
    _panel.ignoresMouseEvents = !_framed;
    _panel.level = NSStatusWindowLevel;
    _panel.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary |
                                NSWindowCollectionBehaviorCanJoinAllApplications | NSWindowCollectionBehaviorIgnoresCycle;
    _canvas = [CaptionCanvas new];
    _canvas.owner = self;
    _canvas.size = 23;
    _canvas.scale = 1;
    _canvas.accessibilityElement = YES;
    _canvas.accessibilityRole = NSAccessibilityStaticTextRole;
    _canvas.accessibilityLabel = @"影片字幕";
    _panel.contentView = _canvas;
    [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(screensChanged:)
        name:NSApplicationDidChangeScreenParametersNotification object:nil];
    return self;
}

- (NSSize)captionSizeIn:(NSRect)available {
    CGFloat width = baseWidth(available), height = _canvas.layoutHeight;
    CGFloat maxScale = MIN(NSWidth(available) / width, NSHeight(available) / height);
    _canvas.scale = MIN(MAX(.5, _preferredScale), maxScale);
    return NSMakeSize(round(width * _canvas.scale), ceil(height * _canvas.scale));
}

- (void)placeSize:(NSSize)size at:(NSPoint)origin within:(NSRect)available {
    origin.x = MIN(MAX(NSMinX(available), origin.x), NSMaxX(available) - size.width);
    origin.y = MIN(MAX(NSMinY(available), origin.y), NSMaxY(available) - size.height);
    NSRect frame = (NSRect){origin, size};
    if (!NSEqualRects(_panel.frame, frame)) [_panel setFrame:frame display:YES];
    _canvas.needsDisplay = YES;
}

- (NSRect)visibleFrameForScreen:(NSScreen *)screen {
    return (screen ?: _panel.screen ?: NSScreen.mainScreen).visibleFrame;
}

- (void)fitOnScreen:(NSScreen *)screen {
    NSRect available = [self visibleFrameForScreen:screen];
    NSPoint origin = _panel.frame.origin;
    if (!_placed) {
        NSString *saved = [NSUserDefaults.standardUserDefaults stringForKey:@"DesktopCaptionOrigin"];
        if (saved.length) {
            NSPoint p = NSPointFromString(saved);
            for (NSScreen *candidate in NSScreen.screens) {
                if (NSPointInRect(p, candidate.visibleFrame)) {
                    available = candidate.visibleFrame;
                    break;
                }
            }
            if (NSPointInRect(p, available)) {
                origin = p;
                _placed = YES;
            }
        }
    }
    if (NSIsEmptyRect(available)) return;
    NSSize size = [self captionSizeIn:available];
    if (!_placed)
        origin = NSMakePoint(round(NSMidX(available) - size.width / 2), round(NSMinY(available) + NSHeight(available) * .09));
    [self placeSize:size at:origin within:available];
    _placed = YES;
}

- (void)resizeFromFrame:(NSRect)frame byFactor:(CGFloat)factor {
    NSRect available = [self visibleFrameForScreen:nil];
    if (NSIsEmptyRect(available)) return;
    _preferredScale = NSWidth(frame) * factor / baseWidth(available);
    NSSize size = [self captionSizeIn:available];
    _preferredScale = _canvas.scale;
    [self placeSize:size at:NSMakePoint(NSMinX(frame), NSMaxY(frame) - size.height) within:available];
}

- (void)finishAdjustment {
    if (!_placed) return;
    [self fitOnScreen:_panel.screen ?: NSScreen.mainScreen];
    NSUserDefaults *defaults = NSUserDefaults.standardUserDefaults;
    [defaults setObject:NSStringFromPoint(_panel.frame.origin) forKey:@"DesktopCaptionOrigin"];
    [defaults setDouble:_preferredScale forKey:@"DesktopCaptionScale"];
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
- (void)updateInteraction {
    _panel.ignoresMouseEvents = !(_framed || _positioning);
    [_panel invalidateCursorRectsForView:_canvas];
    _canvas.needsDisplay = YES;
}
- (void)setNotice:(NSString *)notice {
    if ([_notice isEqualToString:notice]) return;
    BOOL resized = (_notice.length == 0) != (notice.length == 0);
    _notice = [notice copy];
    if (resized && _placed) [self fitOnScreen:_panel.screen ?: NSScreen.mainScreen];
    _canvas.needsDisplay = YES;
}
- (void)setFramed:(BOOL)framed {
    if (_framed == framed) return;
    self.positioning = NO;
    _framed = framed;
    [NSUserDefaults.standardUserDefaults setBool:framed forKey:@"DesktopCaptionFramed"];
    [self updateInteraction];
}
- (void)setPositioning:(BOOL)positioning {
    if (_positioning == positioning || (positioning && _framed)) return;
    _positioning = positioning;
    if (!positioning) [self finishAdjustment];
    [self updateInteraction];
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
