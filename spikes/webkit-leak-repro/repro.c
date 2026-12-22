// SPDX-FileCopyrightText: 2026 Whalesback Systems LLC
// SPDX-License-Identifier: AGPL-3.0-or-later
/* GTK 3 / WebKitGTK 4.1 UI-process memory churn reproducer. */
#include <gtk/gtk.h>
#include <webkit2/webkit2.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static unsigned views_freed, windows_freed;

static void weak_notify(gpointer data, GObject *object)
{
    (void)object;
    ++*(unsigned *)data;
}

typedef enum { LOADING, LOADED, FAILED } LoadState;

static void load_changed(WebKitWebView *view, WebKitLoadEvent event, gpointer data)
{
    (void)view;
    LoadState *state = data;
    if (event == WEBKIT_LOAD_FINISHED && *state == LOADING)
        *state = LOADED;
}

static gboolean load_failed(WebKitWebView *view, WebKitLoadEvent event,
                            const char *uri, GError *error, gpointer data)
{
    (void)view;
    (void)event;
    (void)uri;
    fprintf(stderr, "Load failed: %s\n", error->message);
    *(LoadState *)data = FAILED;
    return TRUE;
}

static void dispatch_for(unsigned milliseconds)
{
    gint64 deadline = g_get_monotonic_time() + milliseconds * 1000LL;
    do {
        g_main_context_iteration(NULL, FALSE);
        g_usleep(1000);
    } while (g_get_monotonic_time() < deadline);
}

static long read_kib(const char *path, const char *field, gboolean heap_only)
{
    FILE *file = fopen(path, "r");
    if (!file) {
        perror(path);
        exit(EXIT_FAILURE);
    }
    char line[4096];
    long value = -1;
    gboolean selected = !heap_only;
    while (fgets(line, sizeof line, file)) {
        if (heap_only && strstr(line, "[heap]\n"))
            selected = TRUE;
        if (selected && g_str_has_prefix(line, field)) {
            value = strtol(line + strlen(field), NULL, 10);
            break;
        }
    }
    fclose(file);
    if (value < 0) {
        fprintf(stderr, "%s missing in %s\n", field, path);
        exit(EXIT_FAILURE);
    }
    return value;
}

static void sample(unsigned cycle)
{
    long heap = read_kib("/proc/self/smaps", "Rss:", TRUE);
    long anonymous = read_kib("/proc/self/smaps_rollup", "Anonymous:", FALSE);
    printf("%u,%ld,%ld,%u,%u\n", cycle, heap, anonymous, views_freed, windows_freed);
    fflush(stdout);
}

static void save_maps(const char *path)
{
    FILE *input = fopen("/proc/self/maps", "r");
    FILE *output = fopen(path, "w");
    if (!input || !output) {
        perror("save maps");
        exit(EXIT_FAILURE);
    }
    char buffer[8192];
    size_t size;
    while ((size = fread(buffer, 1, sizeof buffer, input))) {
        if (fwrite(buffer, 1, size, output) != size) {
            perror(path);
            exit(EXIT_FAILURE);
        }
    }
    if (ferror(input) || fclose(output) == EOF) {
        fprintf(stderr, "Could not save maps to %s\n", path);
        exit(EXIT_FAILURE);
    }
    fclose(input);
}

int main(int argc, char **argv)
{
    char *end;
    long count = argc == 3 ? strtol(argv[1], &end, 10) : 0;
    if (argc != 3 || *end || count <= 0 || count > G_MAXINT) {
        fprintf(stderr, "Usage: %s N MAPS_FILE\n", argv[0]);
        return EXIT_FAILURE;
    }
    if (!gtk_init_check(NULL, NULL)) {
        fprintf(stderr, "GTK could not open the display\n");
        return EXIT_FAILURE;
    }
    fprintf(stderr, "PID %ld, GTK %u.%u.%u, WebKitGTK %u.%u.%u\n",
            (long)getpid(), gtk_get_major_version(), gtk_get_minor_version(),
            gtk_get_micro_version(), webkit_get_major_version(),
            webkit_get_minor_version(), webkit_get_micro_version());
    puts("cycle,heap_rss_kib,anonymous_kib,views_freed,windows_freed");
    sample(0);

    for (unsigned cycle = 1; cycle <= (unsigned)count; ++cycle) {
        GtkWidget *window = gtk_window_new(GTK_WINDOW_TOPLEVEL);
        GtkWidget *view = webkit_web_view_new();
        g_object_weak_ref(G_OBJECT(window), weak_notify, &windows_freed);
        g_object_weak_ref(G_OBJECT(view), weak_notify, &views_freed);
        gtk_window_set_default_size(GTK_WINDOW(window), 640, 480);
        gtk_container_add(GTK_CONTAINER(window), view);

        LoadState state = LOADING;
        g_signal_connect(view, "load-changed", G_CALLBACK(load_changed), &state);
        g_signal_connect(view, "load-failed", G_CALLBACK(load_failed), &state);
        gtk_widget_show_all(window);
        webkit_web_view_load_html(WEBKIT_WEB_VIEW(view),
                                  "<!doctype html><title>Churn</title><p>Hello WebKit</p>", NULL);
        gint64 deadline = g_get_monotonic_time() + 30 * G_TIME_SPAN_SECOND;
        while (state == LOADING && g_get_monotonic_time() < deadline)
            dispatch_for(10);
        if (state == LOADED)
            dispatch_for(150);
        g_signal_handlers_disconnect_by_data(view, &state);
        gtk_widget_destroy(window);
        dispatch_for(250);
        if (state != LOADED) {
            fprintf(stderr, "Window %u did not load successfully\n", cycle);
            return EXIT_FAILURE;
        }
        sample(cycle);
        if (cycle == 1 || cycle == (unsigned)count)
            save_maps(argv[2]);
    }
    /* Give asynchronous cleanup a final opportunity before process exit. */
    dispatch_for(2000);
    fprintf(stderr, "After final settle: views %u/%ld, windows %u/%ld\n",
            views_freed, count, windows_freed, count);
    save_maps(argv[2]);
    return EXIT_SUCCESS;
}
