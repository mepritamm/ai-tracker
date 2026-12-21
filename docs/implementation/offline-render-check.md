# Offline render check

The gate includes an offline render check. It assembles the real page, runs the
whole script bundle in Node against a small stub DOM, and mounts the alternate
UI's session views with fixture sessions from each supported tool. No browser,
server, or network is needed, so it runs anywhere the rest of the gate runs.

It asserts that mounting and updating a session view raises no render-time
exception, that each icon reference resolves to a real sprite symbol, and that
the header, progress panels, and context controls actually render. A renderer
that throws fails the gate instead of silently leaving every later panel empty.

Add coverage by dropping a small session fixture for the tool into the render
fixtures, then add a case that mounts it and asserts the panels it exercises.
Keep fixtures minimal and free of real user data.