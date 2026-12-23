// Runs `body`; if it raises an Objective-C exception, hands its text to `caught` instead of ending the app.
// Swift can't catch these, and AVAudioEngine raises them for ordinary trouble, such as the mic changing while it
// starts. Used by guarded() in AudioRecorder.swift; compiled by v2/install.sh.
#import <Foundation/Foundation.h>

void delegateObjCCatch(void (NS_NOESCAPE ^_Nonnull body)(void), void (NS_NOESCAPE ^_Nonnull caught)(NSString *_Nonnull)) {
    @try {
        body();
    } @catch (NSException *e) {
        caught([NSString stringWithFormat:@"%@: %@", e.name, e.reason]);
    }
}
