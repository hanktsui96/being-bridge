#import <Foundation/Foundation.h>

// 串流寫入在背景執行。網路變慢時只保留下一個最新畫面。
@interface DeckDisplay : NSObject
- (BOOL)openConnector:(NSString *)path disconnected:(void (^)(void))notify;
- (void)present:(NSDictionary *)frame;
- (void)close;
@end
