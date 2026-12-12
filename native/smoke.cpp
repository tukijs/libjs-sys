// Test-only event loop support. Never included in a published archive.
#include <LibCore/EventLoop.h>

extern "C" {
void ak_assertion_handler(char const*);
void* libjs_smoke_loop_create();
void libjs_smoke_loop_destroy(void* loop);

void ak_assertion_handler(char const*) { }
void* libjs_smoke_loop_create() { return new Core::EventLoop; }
void libjs_smoke_loop_destroy(void* loop) { delete static_cast<Core::EventLoop*>(loop); }
}
