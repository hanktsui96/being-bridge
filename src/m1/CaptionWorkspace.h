#import <Cocoa/Cocoa.h>

// 控制窗的閱讀區，只負責呈現。播放狀態與字幕生命週期由 CaptionOverlay 管理。
@interface CaptionWorkspace : NSView
- (instancetype)initWithScroll:(NSScrollView *)scroll status:(NSTextField *)status
                       routing:(NSStackView *)routing sourcePicker:(NSStackView *)picker returnButton:(NSButton *)button;
- (void)showCount:(NSUInteger)count listening:(BOOL)listening paused:(BOOL)paused
            ready:(BOOL)ready error:(BOOL)error;
@end

NSImage *BridgeSymbol(NSString *name, CGFloat points, NSFontWeight weight);
NSBox *BridgeRule(BOOL vertical);
NSStackView *BridgeRow(NSArray<NSView *> *views, CGFloat spacing);
NSSwitch *BridgeSwitch(NSString *title, id target, SEL action);
NSPopover *BridgePreferences(NSPopUpButton *models, NSSwitch *verify, NSSwitch *mute,
                             NSSwitch *original, NSSwitch *previous);
