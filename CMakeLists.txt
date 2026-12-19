cmake_minimum_required(VERSION 3.20)
project(STonSynth C)

set(CMAKE_C_STANDARD 99) # Plus souple que -ansi pour les compilateurs modernes
set(CMAKE_C_STANDARD_REQUIRED ON)

option(STONSYNTH_ENABLE_AUDIO "Enable SDL2 audio output backend" ON)
option(STONSYNTH_ENABLE_AT2150 "Enable AT2150A shared resonant SVF filter extension" ON)

# Outils nécessaires à la génération de code
find_program(M4_EXECUTABLE m4 REQUIRED)
find_program(SED_EXECUTABLE sed REQUIRED)

# Dossier des fichiers générés (dans le dossier de build pour garder les sources propres)
set(GEN_DIR "${CMAKE_CURRENT_BINARY_DIR}/gen")
file(MAKE_DIRECTORY "${GEN_DIR}")

# 1. Génération de include/version.h
set(VERSION_H "${GEN_DIR}/version.h")
add_custom_command(
    OUTPUT "${VERSION_H}"
    COMMAND ${SED_EXECUTABLE} -f "${CMAKE_CURRENT_SOURCE_DIR}/tools/version.sed"
            "${CMAKE_CURRENT_SOURCE_DIR}/changelog.txt" > "${VERSION_H}"
    DEPENDS
        "${CMAKE_CURRENT_SOURCE_DIR}/changelog.txt"
        "${CMAKE_CURRENT_SOURCE_DIR}/tools/version.sed"
    COMMENT "Generating version.h"
)

# 2. Compilation de l'outil générateur de CPU (gen)
add_executable(gen "${CMAKE_CURRENT_SOURCE_DIR}/stonxcpu/gen.c")
set_target_properties(gen PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
target_include_directories(gen PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")

# 3. Génération des fichiers .m4 puis .c pour le CPU 68000
set(GEN_M4_FILES
    "${GEN_DIR}/code.m4"
    "${GEN_DIR}/code0000.m4"
    "${GEN_DIR}/code0300.m4"
    "${GEN_DIR}/code0600.m4"
    "${GEN_DIR}/code0900.m4"
    "${GEN_DIR}/code1200.m4"
    "${GEN_DIR}/code1500.m4"
)

set(GEN_C_FILES
    "${GEN_DIR}/code0000.c"
    "${GEN_DIR}/code0300.c"
    "${GEN_DIR}/code0600.c"
    "${GEN_DIR}/code0900.c"
    "${GEN_DIR}/code1200.c"
    "${GEN_DIR}/code1500.c"
)
set(GEN_CODE_C "${GEN_DIR}/code.c")

add_custom_command(
    OUTPUT "${GEN_DIR}/gendefs.m4"
    COMMAND ${CMAKE_COMMAND} -E copy_if_different
            "${CMAKE_CURRENT_SOURCE_DIR}/stonxcpu/gendefs.m4"
            "${GEN_DIR}/gendefs.m4"
    DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/stonxcpu/gendefs.m4"
)

# Étape A : genhead.m4 + exécution de gen < 68000.def
add_custom_command(
    OUTPUT ${GEN_M4_FILES}
    COMMAND ${CMAKE_COMMAND} -E copy_if_different
            "${CMAKE_CURRENT_SOURCE_DIR}/stonxcpu/genhead.m4"
            "${GEN_DIR}/code.m4"
    COMMAND ${CMAKE_COMMAND} -E chdir "${GEN_DIR}"
            sh -c "'$<TARGET_FILE:gen>' < '${CMAKE_CURRENT_SOURCE_DIR}/stonxcpu/68000.def' >> code.m4"
    DEPENDS
        gen
        "${CMAKE_CURRENT_SOURCE_DIR}/stonxcpu/68000.def"
        "${CMAKE_CURRENT_SOURCE_DIR}/stonxcpu/genhead.m4"
    COMMENT "Generating 68000 .m4 files"
    VERBATIM
)

# Étape B : traduction m4 -> .c
foreach(base code code0000 code0300 code0600 code0900 code1200 code1500)
    add_custom_command(
        OUTPUT "${GEN_DIR}/${base}.c"
        COMMAND ${CMAKE_COMMAND} -E chdir "${GEN_DIR}"
                sh -c "'${M4_EXECUTABLE}' < '${base}.m4' > '${base}.c'"
        DEPENDS
            "${GEN_DIR}/${base}.m4"
            "${GEN_DIR}/gendefs.m4"
        COMMENT "Translating ${base}.m4 -> ${base}.c"
        VERBATIM
    )
endforeach()

# 4. Sources principales de STonSynth
set(UTIL_SRC
    util/utils.c
    util/hash.c
    util/bhash.c
)

set(SHELL_SRC
    shell/ui.c
    shell/vars.c
)

set(EMULC_SRC
    emulc/ecterm.c
    emulc/emulc.c
    emulc/vtime.c
    emulc/ec_keys.c
    emulc/ec_util.c
    emulc/fifo.c
    emulc/rline.c
)

set(MACH_SRC
    machine/acia.c
    machine/boss.c
    machine/mem.c
    machine/audio.c
    machine/hdc.c
    machine/mfp.c
    machine/ocr.c
    machine/syscalls.c
    machine/biosdisk.c
    machine/fdc.c
    machine/ikbd.c
    machine/main.c
    machine/midi.c
    machine/profile.c
    machine/blitter.c
    machine/gemdos.c
    machine/io.c
    machine/memarray.c
    machine/native.c
    machine/stkbd.c
    machine/usart.c
    machine/nf.c
    machine/nfglue.c
)

set(STONX_SRC
    stonxcpu/cpu.c
    stonxcpu/cpubis.c
    stonxcpu/iotab.c
)

# code.c est inclus directement par stonxcpu/cpu.c : ne pas le compiler séparément
set_source_files_properties("${GEN_CODE_C}" PROPERTIES HEADER_FILE_ONLY TRUE)

add_executable(stonsynth
    ${UTIL_SRC}
    ${SHELL_SRC}
    ${EMULC_SRC}
    ${MACH_SRC}
    ${STONX_SRC}
    ${GEN_C_FILES}
    "${VERSION_H}"
    "${GEN_CODE_C}"
)

target_include_directories(stonsynth PRIVATE
    include
    "${GEN_DIR}"
    util
    shell
    emulc
    machine
    stonxcpu
)

# Définitions héritées du Makefile
set(STONCDIR "/usr/local/share/stonc" CACHE PATH "Default STonC data directory")
target_compile_definitions(stonsynth PRIVATE
    IS_BIG_ENDIAN=0
    $<$<PLATFORM_ID:Darwin>:STATFS_USE_STATVFS>
    $<$<NOT:$<PLATFORM_ID:Darwin>>:STATFS_USE_VFS>
    STONCDIR="${STONCDIR}"
)

# Options de compilation (proches du Makefile original, adaptées à GCC/Clang modernes)
if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(stonsynth PRIVATE -Wall -Wextra -O3 -fcommon -funroll-loops -fomit-frame-pointer)
    # Les fichiers générés du CPU génèrent souvent beaucoup de warnings de variables inutilisées
    set_source_files_properties(${GEN_C_FILES} PROPERTIES COMPILE_OPTIONS "-Wno-unused")
endif()

# Bibliothèque mathématique (Linux / macOS / toolchains non-MSVC)
if(NOT MSVC)
    find_library(LIBM_LIBRARY m)
    if(LIBM_LIBRARY)
        target_link_libraries(stonsynth PRIVATE ${LIBM_LIBRARY})
    endif()
endif()

# 5. Dépendance terminal (ncurses)
find_package(Curses REQUIRED)
target_include_directories(stonsynth PRIVATE ${CURSES_INCLUDE_DIRS})
target_link_libraries(stonsynth PRIVATE ${CURSES_LIBRARIES})

# 6. Extension AT2150A
if(STONSYNTH_ENABLE_AT2150)
    target_compile_definitions(stonsynth PRIVATE STONSYNTH_HAS_AT2150=1)
endif()

# 7. Sortie audio SDL2
if(STONSYNTH_ENABLE_AUDIO)
    find_package(SDL2 REQUIRED)
    target_compile_definitions(stonsynth PRIVATE STONSYNTH_HAS_SDL2=1)
    target_link_libraries(stonsynth PRIVATE SDL2::SDL2)
endif()

# 8. Support CoreMIDI natif sur macOS
# (l'alimentation du ring buffer MIDI est dans machine/midi.c ;
#  l'ancien chemin direct YM de midi_coremidi.c a ete supprime :
#  le MIDI doit transiter par l'ACIA pour etre traite par le 68000)
if(APPLE)
    find_library(COREMIDI_FRAMEWORK CoreMIDI REQUIRED)
    find_library(COREFOUNDATION_FRAMEWORK CoreFoundation REQUIRED)
    target_compile_definitions(stonsynth PRIVATE STONSYNTH_HAS_COREMIDI=1)
    target_link_libraries(stonsynth PRIVATE ${COREMIDI_FRAMEWORK} ${COREFOUNDATION_FRAMEWORK})
endif()

