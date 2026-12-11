#import <Cocoa/Cocoa.h>

// 一句的一行。文字位置採 NSString 的 UTF-16 索引，顯示邊界落在完整字素或單詞。
@interface CaptionLine : NSObject
@property (nonatomic, readonly) NSString *visibleText;
@property (nonatomic, readonly) NSRange newestRange;
@property (nonatomic, readonly) NSTimeInterval lastReveal;
@property (nonatomic) BOOL provisional;
- (void)setText:(NSString *)text at:(NSTimeInterval)now animate:(BOOL)animate;
- (BOOL)advanceAt:(NSTimeInterval)now;
- (BOOL)needsFrameAt:(NSTimeInterval)now;
@end

@interface DesktopCaptions : NSObject
@property (nonatomic, readonly) NSPanel *panel;
@property (nonatomic) BOOL framed;
@property (nonatomic, copy) NSString *notice;
@property (nonatomic) BOOL positioning;
@property (nonatomic, copy) void (^didPosition)(void);
- (void)showOnScreen:(NSScreen *)screen;
- (void)hide;
- (void)displayLines:(NSArray<CaptionLine *> *)lines showOriginal:(BOOL)original size:(CGFloat)size;
- (void)displayLines:(NSArray<CaptionLine *> *)lines previous:(NSArray<CaptionLine *> *)previous
        showOriginal:(BOOL)original size:(CGFloat)size;
@end
