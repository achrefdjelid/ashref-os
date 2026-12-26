/* Used for the compositor alone, and only on a computer whose display driver offers a 3D device (renderD*) without being able to draw
 * in 3D: a virtual machine without 3D, or a card whose 3D part is switched off or not known yet. Mesa then draws on the processor,
 * but asks that 3D device for the picture's memory, which the kernel refuses; the desktop would end before its first picture.
 * The display device (card*) of the same driver hands the memory out, so it is opened in its place. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <dirent.h>

static const char *display(const char *path, char *room, size_t size) {
    static const char want[] = "/dev/dri/renderD";
    if (!path || strncmp(path, want, sizeof want - 1)) return path;
    char dir[96];
    snprintf(dir, sizeof dir, "/sys/class/drm/%.24s/device/drm", path + 9);
    DIR *d = opendir(dir);
    if (!d) return path;
    for (struct dirent *e; (e = readdir(d));)
        if (!strncmp(e->d_name, "card", 4)) { snprintf(room, size, "/dev/dri/%.24s", e->d_name); path = room; break; }
    closedir(d);
    return path;
}

#define OPEN(name) \
    int name(const char *path, int flags, ...) { \
        static int (*real)(const char *, int, ...); \
        if (!real) real = (int (*)(const char *, int, ...))dlsym(RTLD_NEXT, #name); \
        mode_t mode = 0; \
        if (flags & (O_CREAT | __O_TMPFILE)) { va_list a; va_start(a, flags); mode = va_arg(a, mode_t); va_end(a); } \
        char room[64]; \
        return real(display(path, room, sizeof room), flags, mode); \
    }
OPEN(open)
OPEN(open64)
