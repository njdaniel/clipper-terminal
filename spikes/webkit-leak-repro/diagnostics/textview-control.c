// SPDX-FileCopyrightText: 2026 Whalesback Systems LLC
// SPDX-License-Identifier: AGPL-3.0-or-later
#include <gtk/gtk.h>
#include <stdio.h>

static void weak(gpointer data, GObject *object)
{
    (void)object;
    ++*(unsigned *)data;
}
int main(void)
{
    gtk_init(NULL, NULL);
    unsigned unref = 0, destroy = 0;
    for (unsigned i = 0; i < 20; ++i) {
        GtkWidget *widget = gtk_text_view_new();
        g_object_ref_sink(widget);
        g_object_weak_ref(G_OBJECT(widget), weak, &unref);
        g_object_unref(widget);
    }
    for (unsigned i = 0; i < 20; ++i) {
        GtkWidget *widget = gtk_text_view_new();
        g_object_ref_sink(widget);
        g_object_weak_ref(G_OBJECT(widget), weak, &destroy);
        gtk_widget_destroy(widget);
        g_object_unref(widget);
    }
    printf("GtkTextView: unref %u/20, destroy+unref %u/20\n", unref, destroy);
    return 0;
}
