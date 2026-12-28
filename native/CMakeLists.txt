# Static native dependencies for the upstream Rust LibJS embedding API.
cmake_minimum_required(VERSION 3.30)
project(libjs_native LANGUAGES C CXX)

if(WIN32)
    if(NOT CMAKE_CXX_COMPILER_ID STREQUAL "Clang" OR NOT MSVC OR NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
        message(FATAL_ERROR "Windows builds require x86-64 clang-cl and the Windows SDK")
    endif()
    # Match Cargo's default dynamic release CRT in both Rust profiles.
    set(CMAKE_MSVC_RUNTIME_LIBRARY MultiThreadedDLL)
    add_compile_definitions(U_STATIC_IMPLEMENTATION)
endif()

if(APPLE)
    enable_language(OBJCXX)
endif()

set(LADYBIRD_SOURCE_DIR "" CACHE PATH "Pinned Ladybird checkout")
set(LIBJS_LADYBIRD_REVISION "" CACHE STRING "Expected Ladybird revision")
set(LLVM_LIBC_INCLUDE_DIR "" CACHE PATH "Directory containing llvm-libc/")
set(BUILD_SHARED_LIBS OFF)
set(ENABLE_INSTALL_HEADERS OFF)
set(ENABLE_JS_JIT ON)
set(LADYBIRD_BASELINE_CPU_TARGET ON)
set(LADYBIRD_BROWSER_NAME "LibJS")
set(LADYBIRD_BROWSER_VERSION "${LIBJS_LADYBIRD_REVISION}")
list(APPEND CMAKE_MODULE_PATH "${LADYBIRD_SOURCE_DIR}/Meta/CMake")

find_package(Git REQUIRED)
execute_process(
    COMMAND "${GIT_EXECUTABLE}" -C "${LADYBIRD_SOURCE_DIR}" rev-parse HEAD
    OUTPUT_VARIABLE ladybird_revision
    OUTPUT_STRIP_TRAILING_WHITESPACE
    COMMAND_ERROR_IS_FATAL ANY
)
if(NOT ladybird_revision STREQUAL LIBJS_LADYBIRD_REVISION)
    message(FATAL_ERROR "Expected Ladybird ${LIBJS_LADYBIRD_REVISION}, found ${ladybird_revision}")
endif()

include(FetchContent)
set(MI_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(MI_BUILD_SHARED OFF CACHE BOOL "" FORCE)
set(MI_BUILD_OBJECT OFF CACHE BOOL "" FORCE)
set(MI_OVERRIDE OFF CACHE BOOL "" FORCE)
set(MI_USE_CXX ON CACHE BOOL "" FORCE)
FetchContent_Declare(mimalloc
    URL https://github.com/microsoft/mimalloc/archive/refs/tags/v2.2.7.tar.gz
    URL_HASH SHA256=8e0ed89907a681276bff2e49e9a048b47ba51254ab60daf6b3c220acac456a95
)
FetchContent_MakeAvailable(mimalloc)
add_library(mimalloc ALIAS mimalloc-static)
FetchContent_Declare(fast_float
    URL https://github.com/fastfloat/fast_float/archive/refs/tags/v8.3.3.tar.gz
    URL_HASH SHA256=4dd695f051893c8218faf2ed9871fa4a4990aa6aee2d3190ed7bfa2e83092245
)
FetchContent_MakeAvailable(fast_float)
set(ZMIJ_TEST OFF CACHE BOOL "" FORCE)
set(ZMIJ_EXAMPLE OFF CACHE BOOL "" FORCE)
# Ladybird's own vcpkg port applies this patch so zmij builds with Clang 19.
FetchContent_Declare(zmij
    URL https://github.com/vitaut/zmij/archive/refs/tags/v1.2.tar.gz
    URL_HASH SHA256=13e11c9309fab358d5b6f656050e4f3efa1d20ecf15958ae9055382d07b0268f
    PATCH_COMMAND "${GIT_EXECUTABLE}" apply
        "${LADYBIRD_SOURCE_DIR}/Meta/CMake/vcpkg/overlay-ports/zmij/001-explicit-array-sizes.patch"
)
FetchContent_MakeAvailable(zmij)
set(SIMDUTF_TESTS OFF CACHE BOOL "" FORCE)
set(SIMDUTF_TOOLS OFF CACHE BOOL "" FORCE)
set(SIMDUTF_BENCHMARKS OFF CACHE BOOL "" FORCE)
FetchContent_Declare(simdutf
    URL https://github.com/simdutf/simdutf/archive/refs/tags/v9.3.3.tar.gz
    URL_HASH SHA256=441e374e8629bd8469f6d5cde9f0fa17ef3ad158aeb077791606d8aa73b565ef
)
FetchContent_MakeAvailable(simdutf)
set(ICU_USE_STATIC_LIBS ON)
find_package(ICU 78.3 EXACT REQUIRED COMPONENTS data i18n uc)
find_package(Threads REQUIRED)
find_package(Python3 REQUIRED COMPONENTS Interpreter)

include(compile_options)
include(rust_crate)
include(targets)

# Ladybird's clang plugins are optional development checks.
add_library(GenericClangPlugin INTERFACE)
add_library(JSClangPlugin INTERFACE)

include_directories("${LADYBIRD_SOURCE_DIR}")
include_directories("${LADYBIRD_SOURCE_DIR}/Libraries")
include_directories("${CMAKE_BINARY_DIR}")
include_directories("${CMAKE_BINARY_DIR}/Libraries")

foreach(library IN ITEMS
    AK
    Libraries/LibUnicode
    Libraries/LibTextCodec
    Libraries/LibCore
    Libraries/LibThreading
    Libraries/LibGC
)
    add_subdirectory("${LADYBIRD_SOURCE_DIR}/${library}" "${library}")
endforeach()

add_library(libjs_host_loop STATIC host_loop.cpp)
target_include_directories(libjs_host_loop PRIVATE "${CMAKE_BINARY_DIR}/Libraries/LibGC")
target_link_libraries(libjs_host_loop PRIVATE LibCore LibGC)
target_compile_definitions(libjs_host_loop PRIVATE
    LIBJS_ENGINE_REVISION="${LIBJS_LADYBIRD_REVISION}"
    LIBJS_ENGINE_SNAPSHOT="${LIBJS_ENGINE_SNAPSHOT}"
)
