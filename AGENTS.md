# Launcher changes

- Keep the overlay theme-native. Use Omarchy's `Style` and colors, render
  provider data as plain text except for explicitly sanitized Markdown, and
  keep both mouse and keyboard paths working.
- Design regression tests around the boundary being changed before implementing
  it: stale action replies, changed results, repeated saves, disabled sources,
  invalid inputs, and unavailable helpers are good starting points.
- Bind actions to the displayed selection token and the specific action shown.
  Keep history as references, not executable payloads. Treat script output,
  clipboard data, subprocess output, and Claude responses as untrusted input.
  Document any new command execution, network, clipboard, or privilege behavior.
- Run the Python and offscreen QML tests from the README. Use a disposable home
  and fake providers for fixture tests and screenshots. Review the resulting
  diff for bugs and security issues separately from implementation.
- For clipboard ownership changes, also run the private Wayland tests. Verify
  that expiry survives backend death and that a replacement offer stays intact.
- Before a Marketplace submission, run `omarchy plugin validate .`, check the
  current Marketplace submission requirements, and refresh `preview.png` when
  the UI changes materially. The automated baseline covers the public commit;
  passing the local checks is not an approval.
