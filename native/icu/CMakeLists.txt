# Native static ICU libraries. Use ICU's shipped little-endian data archive, so no
# Unix shell, make, MSBuild, or host ICU tools are required on Windows.
cmake_minimum_required(VERSION 3.30)
project(tuki_icu LANGUAGES C CXX)
if(NOT WIN32 OR NOT CMAKE_CXX_COMPILER_ID STREQUAL "Clang")
    message(FATAL_ERROR "This ICU build requires Windows clang-cl")
endif()
set(ICU_SOURCE_DIR "" CACHE PATH "Extracted ICU source directory")
set(CMAKE_MSVC_RUNTIME_LIBRARY MultiThreadedDLL)
set(CMAKE_CXX_STANDARD 17)
add_compile_definitions(U_STATIC_IMPLEMENTATION U_PLATFORM_USES_ONLY_WIN32_API=1
    UCONFIG_NO_PLUGINS=1 _CRT_SECURE_NO_WARNINGS)
file(GLOB common_sources "${ICU_SOURCE_DIR}/common/*.cpp" "${ICU_SOURCE_DIR}/common/*.c")
file(GLOB i18n_sources "${ICU_SOURCE_DIR}/i18n/*.cpp" "${ICU_SOURCE_DIR}/i18n/*.c")
add_library(icuuc STATIC ${common_sources})
target_compile_definitions(icuuc PRIVATE U_COMMON_IMPLEMENTATION)
target_include_directories(icuuc PUBLIC "${ICU_SOURCE_DIR}/common")
add_library(icui18n STATIC ${i18n_sources})
target_compile_definitions(icui18n PRIVATE U_I18N_IMPLEMENTATION)
target_include_directories(icui18n PRIVATE "${ICU_SOURCE_DIR}/i18n")
target_link_libraries(icui18n PUBLIC icuuc)
# clang's #embed reads the unmodified release data without a huge generated source.
file(WRITE "${CMAKE_CURRENT_BINARY_DIR}/data.c"
    "__declspec(align(16)) const unsigned char icudt78_dat[] = {\n#embed \"${ICU_SOURCE_DIR}/data/in/icudt78l.dat\"\n};\n")
add_library(icudata STATIC "${CMAKE_CURRENT_BINARY_DIR}/data.c")
target_compile_options(icudata PRIVATE /clang:-std=c23 /clang:-Wno-c23-extensions)
install(TARGETS icuuc icui18n icudata ARCHIVE DESTINATION lib)
install(DIRECTORY "${ICU_SOURCE_DIR}/common/unicode" "${ICU_SOURCE_DIR}/i18n/unicode"
    DESTINATION include FILES_MATCHING PATTERN "*.h")
