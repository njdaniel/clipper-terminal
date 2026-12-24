# Upstream reports for #11 (2026-12-22)

Both bugs were already reported upstream, so we added evidence to the existing reports instead of filing duplicates.

| Bug | Upstream | Status |
|---|---|---|
| tao: unbounded Linux redraw queue | [tauri-apps/tao#1335](https://github.com/tauri-apps/tao/issues/1335) (open since 2026-09; same root cause, proposes a coalescing fix) | Comment posted 2026-12-22: [issuecomment-7957097543](https://github.com/tauri-apps/tao/issues/1335#issuecomment-7957097543), text in `tao-1335-comment-posted.md` |
| WebKitGTK: GTK3 dispose leaves the KeyBindingTranslator GtkTextView parented | [WebKit bug 285617](https://bugs.webkit.org/show_bug.cgi?id=285617) (NEW since 2025-01; same missing unparent) | Comment drafted (`webkit-285617-comment-draft.md`); the maintainer posts it from a Bugzilla account |

The "DRAFT upstream issue (not filed)" sections in the reproducer branches (`spike/00c-tao-draw-repro`,
`spike/00c-webkit-leak-repro`) are superseded by this table.
