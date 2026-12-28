/*
 * LibCore host event-loop integration. LibCore schedules LibGC's maintenance timers and
 * deferred calls through an EventLoopManager. This manager forwards timer registration
 * to host callbacks and dispatches LibCore events on the owning thread when
 * the host reports them due. It mirrors the contract of Ladybird's Qt adapter: weak
 * receiver references and timer generations reject stale deliveries.
 *
 * JavaScript embedding uses libjs_rust::api. The heap statistics adapter below
 * also exposes LibGC diagnostics not yet available through its C API.
 */

#include <LibCore/EventLoop.h>
#include <LibCore/EventLoopImplementation.h>
#include <LibCore/EventReceiver.h>

#include <LibCore/ThreadEventQueue.h>
#include <LibCore/Timer.h>
#include <AK/JsonArray.h>
#include <AK/JsonObject.h>
#include <LibGC/BlockDescriptor.h>
#include <LibGC/CAPI.h>
#include <LibGC/CellTypeInfo.h>
#include <LibGC/Heap.h>

#include <algorithm>
#include <cstdint>
#include <map>
#include <memory>
#include <mutex>
#include <thread>
#include <vector>

extern "C" {
char const* libjs_native_revision();
char const* libjs_native_engine_snapshot();

char const* libjs_native_revision() { return LIBJS_ENGINE_REVISION; }
char const* libjs_native_engine_snapshot() { return LIBJS_ENGINE_SNAPSHOT; }

struct TokioCallbacks {
    void (*schedule)(void*, intptr_t, uint64_t, bool);
    void (*cancel)(void*, intptr_t);
    void (*wake)(void*);
    void (*unsupported)(void*, uint32_t);
};

bool tuki_core_attach(TokioCallbacks, void*, void*);
void tuki_core_detach();
bool tuki_core_fire_timer(intptr_t);
size_t tuki_core_dispatch_events();
bool tuki_core_has_events();
void* tuki_core_test_receiver_create();
void tuki_core_test_receiver_destroy(void*);
uint64_t tuki_core_test_receiver_calls(void*);
void tuki_core_test_receiver_start(void*, uint64_t);
void tuki_core_test_receiver_cancel(void*);
void tuki_core_test_defer_from_thread(void*);

// AK calls this optional hook before it reports a failed assertion and traps. Defining it
// resolves AK's weak reference without a platform-specific linker flag; AK still prints
// the message and traps afterwards.
void ak_assertion_handler(char const*);
}

namespace {

struct TimerRegistration {
    WeakPtr<Core::EventReceiver> receiver;
    uint64_t generation;
};

struct Endpoint {
    Endpoint(TokioCallbacks callbacks, void* context, void* wake_context)
        : callbacks(callbacks)
        , context(context)
        , wake_context(wake_context)
    {
    }

    TokioCallbacks callbacks;
    void* context;
    void* wake_context;
    std::thread::id owner { std::this_thread::get_id() };
    std::map<intptr_t, TimerRegistration> timers;
    intptr_t next_timer { 1 };
    std::unique_ptr<Core::EventLoop> loop;
};

thread_local Endpoint* current_endpoint = nullptr;
std::mutex endpoints_mutex;
std::vector<Endpoint*> endpoints;

Endpoint& endpoint()
{
    VERIFY(current_endpoint);
    VERIFY(current_endpoint->owner == std::this_thread::get_id());
    return *current_endpoint;
}

void wake_all()
{
    // did_post_event() has no destination argument. A sender may be on another thread.
    // Holding the registry lock keeps each wake context alive until its notification returns.
    std::lock_guard guard(endpoints_mutex);
    for (auto* target : endpoints)
        target->callbacks.wake(target->wake_context);
}

class TokioImplementation final : public Core::EventLoopImplementation {
public:
    int exec() override
    {
        endpoint().callbacks.unsupported(endpoint().context, 1);
        return -1;
    }

    size_t pump(PumpMode mode) override
    {
        if (mode == PumpMode::WaitForEvents) {
            endpoint().callbacks.unsupported(endpoint().context, 2);
            // A caller that spins on an unsupported blocking pump must not busy-wait.
            VERIFY_NOT_REACHED();
        }
        return m_thread_event_queue.process();
    }

    void quit(int code) override { request_exit(code); }
    void wake() override { wake_all(); }
};

class TokioManager final : public Core::EventLoopManager {
public:
    NonnullOwnPtr<Core::EventLoopImplementation> make_implementation() override
    {
        return adopt_own(*new TokioImplementation);
    }

    intptr_t register_timer(
        Core::EventReceiver& receiver, AK::Duration interval, bool reload) override
    {
        auto& target = endpoint();

        VERIFY(!interval.is_negative());

        if (target.next_timer == INTPTR_MAX) {
            target.callbacks.unsupported(target.context, 5);
            return 0;
        }

        auto id = target.next_timer++;
        target.timers.emplace(
            id, TimerRegistration { receiver.make_weak_ptr(), receiver.timer_generation() });
        target.callbacks.schedule(target.context, id, interval.to_nanoseconds(), reload);
        return id;
    }

    void unregister_timer(intptr_t id) override
    {
        auto& target = endpoint();
        target.timers.erase(id);
        target.callbacks.cancel(target.context, id);
    }

    void register_notifier(Core::Notifier&) override { unsupported(3); }
    void unregister_notifier(Core::Notifier&) override { unsupported(3); }
    void did_post_event() override { wake_all(); }
    int register_signal(int, Function<void(int)>) override
    {
        unsupported(4);
        return -1;
    }
    void unregister_signal(int) override { unsupported(4); }

private:
    static void unsupported(uint32_t operation)
    {
        endpoint().callbacks.unsupported(endpoint().context, operation);
    }
};

struct TestReceiver {
    std::shared_ptr<uint64_t> calls { std::make_shared<uint64_t>(0) };
    NonnullRefPtr<Core::Timer> timer { Core::Timer::create() };

    TestReceiver()
    {
        timer->set_single_shot(true);
        timer->on_timeout = [counter = calls] { ++*counter; };
    }
};

}

extern "C" {

void ak_assertion_handler(char const*) { }

bool tuki_core_attach(TokioCallbacks callbacks, void* context, void* wake_context)
{
    if (current_endpoint || Core::EventLoop::is_running())
        return false;

    // LibCore's manager is process-wide and cannot be replaced after its first use.
    static std::once_flag installed;
    std::call_once(installed, [] {
        static auto* manager = new TokioManager;
        Core::EventLoopManager::install(*manager);
    });

    auto* target = new Endpoint { callbacks, context, wake_context };
    current_endpoint = target;
    target->loop = std::make_unique<Core::EventLoop>();

    std::lock_guard guard(endpoints_mutex);
    endpoints.push_back(target);
    return true;
}

void tuki_core_detach()
{
    auto& target = endpoint();
    target.loop.reset();
    Core::ThreadEventQueue::destroy_current();

    for (auto const& [id, registration] : target.timers)
        target.callbacks.cancel(target.context, id);
    target.timers.clear();

    {
        std::lock_guard guard(endpoints_mutex);
        std::erase(endpoints, &target);
    }

    current_endpoint = nullptr;
    delete &target;
}

bool tuki_core_fire_timer(intptr_t id)
{
    auto& target = endpoint();
    auto found = target.timers.find(id);
    if (found == target.timers.end())
        return false;

    auto generation = found->second.generation;
    auto receiver = found->second.receiver.strong_ref();
    if (!receiver)
        return false;

    // Match the Qt adapter: generation validation remains in EventReceiver::event().
    Core::TimerEvent event { generation };
    receiver->dispatch_event(event);
    return true;
}

size_t tuki_core_dispatch_events() { return Core::ThreadEventQueue::current().process(); }

bool tuki_core_has_events() { return Core::ThreadEventQueue::current().has_pending_events(); }

void* tuki_core_test_receiver_create() { return new TestReceiver; }
void tuki_core_test_receiver_destroy(void* receiver)
{
    delete static_cast<TestReceiver*>(receiver);
}
uint64_t tuki_core_test_receiver_calls(void* receiver)
{
    return *static_cast<TestReceiver*>(receiver)->calls;
}
void tuki_core_test_receiver_start(void* receiver, uint64_t nanoseconds)
{
    static_cast<TestReceiver*>(receiver)->timer->start(AK::Duration::from_nanoseconds(nanoseconds));
}
void tuki_core_test_receiver_cancel(void* receiver)
{
    static_cast<TestReceiver*>(receiver)->timer->stop();
}
void tuki_core_test_defer_from_thread(void* receiver)
{
    auto reference = Core::EventLoop::current_weak();
    auto counter = std::weak_ptr(static_cast<TestReceiver*>(receiver)->calls);
    std::thread sender([reference, counter] {
        reference->deferred_invoke([counter] {
            if (auto live = counter.lock())
                ++*live;
        });
    });
    sender.join();
}
}

// LibGC's census includes allocated cells (after completing any pending sweep),
// external storage reported by each allocator, and its reserved heap blocks.
// Unlike allocation counters, these values describe the heap now rather than the
// cumulative allocation rate. No new garbage collection is requested here.
extern "C" {
struct TukiHeapStatistics {
    uint64_t total;
    uint64_t used;
    uint64_t external;
    uint64_t array_buffers;
};

void tuki_heap_statistics(GCHeap* raw, TukiHeapStatistics* out);

void tuki_heap_statistics(GCHeap* raw, TukiHeapStatistics* out)
{
    auto& heap = *reinterpret_cast<GC::Heap*>(raw);
    VERIFY(heap.is_on_owner_thread());
    auto census = heap.census();
    TukiHeapStatistics statistics {};
    statistics.total = census.get_u64("block_bytes"sv).value();
    statistics.used = census.get_u64("live_bytes"sv).value();
    census.get_array("allocators"sv).value().for_each([&](AK::JsonValue const& value) {
        auto const& allocator = value.as_object();
        auto external = allocator.get_u64("external_bytes"sv).value();
        statistics.external += external;
        // The pinned LibJS revision isolates ArrayBuffer cells in this named
        // allocator. Its external-memory callback counts backing-store capacity,
        // not views or detached storage.
        if (allocator.get_string("name"sv).value() == "ArrayBuffer"sv)
            statistics.array_buffers += external;
    });
    *out = statistics;
}
}

// Diagnostic JSON is borrowed only for the duration of the sink call. The embedder
// copies it before returning. No heap addresses may be used as live object handles.
extern "C" {
using TukiHeapJsonSink = void (*)(void*, char const*, size_t);
void tuki_heap_census(GCHeap*, void*, TukiHeapJsonSink);
void tuki_heap_graph(GCHeap*, void*, TukiHeapJsonSink);

void tuki_heap_census(GCHeap* raw, void* context, TukiHeapJsonSink sink)
{
    auto& heap = *reinterpret_cast<GC::Heap*>(raw);
    VERIFY(heap.is_on_owner_thread());
    auto json = heap.census().serialized();
    sink(context, json.bytes_as_string_view().characters_without_null_termination(), json.bytes_as_string_view().length());
}

void tuki_heap_graph(GCHeap* raw, void* context, TukiHeapJsonSink sink)
{
    auto& heap = *reinterpret_cast<GC::Heap*>(raw);
    VERIFY(heap.is_on_owner_thread());
    auto graph = heap.dump_graph();
    AK::JsonObject sized_graph;
    graph.for_each_member([&](auto const& key, auto const& value) {
        if (key == "stack_frames"sv) {
            sized_graph.set(key, value);
            return;
        }
        // These addresses come from the collector's own stabilized walk. No VM
        // allocation or collection occurs between that walk and these reads.
        auto address = key.template to_number<FlatPtr>();
        VERIFY(address.has_value());
        auto const* cell = reinterpret_cast<GC::Cell const*>(address.value());
        auto const& descriptor = GC::block_descriptor_for(cell);
        VERIFY(descriptor.heap == &heap);
        auto const& type = cell->type_info();
        u64 external = 0;
        if (cell->state() == GC::Cell::State::Live && type.external_memory_size)
            external = type.external_memory_size(cell);
        auto node = value.as_object();
        node.set("cell_size"sv, static_cast<u64>(descriptor.cell_size));
        node.set("external_size"sv, external);
        node.set("cell_kind"sv, static_cast<u32>(type.kind));
        sized_graph.set(key, move(node));
    });
    auto json = sized_graph.serialized();
    sink(context, json.bytes_as_string_view().characters_without_null_termination(), json.bytes_as_string_view().length());
}
}
