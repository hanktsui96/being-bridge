#import "DesktopCaptions.h"

static BOOL characterByCharacter(NSString *cluster) {
    UTF32Char scalar = [cluster characterAtIndex:0];
    if (CFStringIsSurrogateHighCharacter(scalar) && cluster.length > 1)
        scalar = CFStringGetLongCharacterForSurrogatePair(scalar, [cluster characterAtIndex:1]);
    return (scalar >= 0x2e80 && scalar <= 0x31ff) || (scalar >= 0x3400 && scalar <= 0x9fff) ||
           (scalar >= 0xf900 && scalar <= 0xfaff) || (scalar >= 0xff66 && scalar <= 0xff9f) ||
           (scalar >= 0x1b000 && scalar <= 0x1b16f) || (scalar >= 0x20000 && scalar <= 0x323af);
}

static NSIndexSet *revealStops(NSString *text) {
    NSRange all = NSMakeRange(0, text.length);
    NSMutableIndexSet *words = [NSMutableIndexSet indexSet], *ends = [NSMutableIndexSet indexSet];
    [text enumerateSubstringsInRange:all options:NSStringEnumerationByWords | NSStringEnumerationSubstringNotRequired
                          usingBlock:^(NSString *word, NSRange r, NSRange enclosing, BOOL *stop) {
        (void)word; (void)enclosing; (void)stop;
        [words addIndexesInRange:r];
        [ends addIndex:NSMaxRange(r)];
    }];
    NSMutableIndexSet *stops = [NSMutableIndexSet indexSet];
    [text enumerateSubstringsInRange:all options:NSStringEnumerationByComposedCharacterSequences
                          usingBlock:^(NSString *cluster, NSRange r, NSRange enclosing, BOOL *stop) {
        (void)enclosing; (void)stop;
        if ([cluster rangeOfCharacterFromSet:NSCharacterSet.whitespaceAndNewlineCharacterSet.invertedSet].location == NSNotFound) return;
        if (characterByCharacter(cluster) || ![words containsIndex:r.location] || [ends containsIndex:NSMaxRange(r)])
            [stops addIndex:NSMaxRange(r)];
    }];
    if (text.length && stops.lastIndex != text.length) [stops addIndex:text.length];
    return stops;
}

@implementation CaptionLine {
    NSString *_target;
    NSIndexSet *_stops;
    NSUInteger _shown;
    NSTimeInterval _next, _beat;
}

- (NSString *)visibleText { return [_target substringToIndex:_shown] ?: @""; }

- (void)setText:(NSString *)text at:(NSTimeInterval)now animate:(BOOL)animate {
    if ([_target isEqualToString:text] && (animate || _shown == text.length)) return;
    NSString *old = _target ?: @"";
    NSUInteger oldLength = _shown;
    NSUInteger readUnits = [_stops countOfIndexesInRange:NSMakeRange(0, _shown + 1)];
    BOOL wasTyping = _shown < old.length;
    _target = [text copy];
    _stops = animate ? revealStops(text) : nil;
    _newestRange = NSMakeRange(0, 0);
    if (!animate || !text.length) { _shown = text.length; return; }
    // 修訂已讀部分時，對齊仍相同的句尾；否則保留已讀單位數，直接換上修正。
    BOOL samePrefix = oldLength <= text.length && [text compare:[old substringToIndex:oldLength] options:NSLiteralSearch
                                                         range:NSMakeRange(0, oldLength)] == NSOrderedSame;
    if (oldLength && !samePrefix) {
        NSUInteger a = old.length, b = text.length;
        while (a && b && [old characterAtIndex:a - 1] == [text characterAtIndex:b - 1]) { a--; b--; }
        if (a < oldLength) {
            NSUInteger mapped = b + oldLength - a;
            _shown = [_stops indexGreaterThanOrEqualToIndex:mapped];
        } else {
            _shown = 0;
            for (NSUInteger n = 0; n < readUnits && _shown < text.length; n++)
                _shown = [_stops indexGreaterThanIndex:_shown];
        }
        if (_shown == NSNotFound) _shown = text.length;
    } else if (_shown && ![_stops containsIndex:_shown]) {
        // 連續事件可補足同一單詞或組合字素。
        _shown = [_stops indexGreaterThanOrEqualToIndex:_shown];
    }
    NSUInteger pending = [_stops countOfIndexesInRange:NSMakeRange(_shown + 1, text.length - _shown)];
    if (!pending) return;
    _beat = MAX(1.0 / 60, MIN(0.052, 0.40 / pending));
    _next = !oldLength ? now : (wasTyping ? MIN(_next, now + _beat) : now + _beat);
    [self advanceAt:now];
}

- (BOOL)advanceAt:(NSTimeInterval)now {
    if (_shown >= _target.length || now < _next) return NO;
    NSUInteger start = _shown;
    _shown = [_stops indexGreaterThanIndex:_shown];
    // 即使主執行緒晚醒，也只前進一個單位，下一幀再繼續。
    _next = MAX(_next + _beat, now + 1.0 / 120);
    _newestRange = NSMakeRange(start, _shown - start);
    _lastReveal = now;
    return YES;
}

- (BOOL)needsFrameAt:(NSTimeInterval)now {
    return _shown < _target.length || (_newestRange.length && now - _lastReveal < 0.09);
}
@end
