// SPDX-FileCopyrightText: 2026 Whalesback Systems LLC
// SPDX-License-Identifier: AGPL-3.0-or-later
/* Optional LD_PRELOAD probe for short GTK UI-thread runs. */
#define _GNU_SOURCE
#include <gtk/gtk.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <unistd.h>

static _Thread_local GObject *objects[512];
static _Thread_local unsigned created, notified;
static void weak(gpointer data, GObject *object)
{
    (void)object;
    *(GObject **)data = NULL;
    ++notified;
}

GtkWidget *gtk_text_view_new(void)
{
    GtkWidget *(*next)(void) = dlsym(RTLD_NEXT, "gtk_text_view_new");
    GtkWidget *widget = next();
    if (created < G_N_ELEMENTS(objects)) {
        GObject **slot = &objects[created++];
        *slot = G_OBJECT(widget);
        g_object_weak_ref(*slot, weak, slot);
        fprintf(stderr, "textview %p new ref_count=%u floating=%d\n", (void *)widget,
                G_OBJECT(widget)->ref_count, g_object_is_floating(widget));
    }
    return widget;
}

void g_object_unref(gpointer object)
{
    static _Thread_local void (*next)(gpointer);
    if (!next)
        next = dlsym(RTLD_NEXT, "g_object_unref");
    for (unsigned i = 0; i < created; ++i) {
        if (objects[i] == object && object) {
            Dl_info caller;
            if (dladdr(__builtin_return_address(0), &caller))
                fprintf(stderr, "textview %p unref ref_count=%u %s+%zx\n", object,
                        G_OBJECT(object)->ref_count, caller.dli_fname,
                        (size_t)((uintptr_t)__builtin_return_address(0) - (uintptr_t)caller.dli_fbase));
            break;
        }
    }
    next(object);
}

__attribute__((destructor)) static void report(void)
{
    if (created)
        fprintf(stderr, "PID %ld textview weak notifications %u/%u\n", (long)getpid(), notified, created);
}
