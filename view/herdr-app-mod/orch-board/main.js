// The herdr-orchestra run board in the Herdr desktop app (herdr-app). Installed by `orch view plugin link`.
// Command palette: "orch: run board" (mod.open). It starts `orch board` in a herdr-core terminal, in the folder of
// the terminal you were in, and shows it in a window over your tabs with a thin title bar. `q` in the board, or ✕,
// closes it. Herdr in a terminal uses the herdr plugin in ../herdr-plugin instead (prefix+a).
//
// Two roles, by props:
//   opener (mod.open, no props): starts the board terminal, opens the window, closes itself;
//          shows the error instead when the board can't start.
//   bar    ({ bar: true, terminal }): the window's title bar; ends the board terminal when the window goes.

import { View, div } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { hc, run, props, focused, spaces, theme, openOverlay, closeOverlay, checking } from "herdr";

// orch on PATH (the core loads the login shell's exports), else where install.sh puts it
const BOARD = 'if command -v orch >/dev/null 2>&1; then exec orch board; else exec "$HOME/.local/bin/orch" board; fi';

export default class OrchBoard extends View {
  init(_props, cx) {
    this.error = null;
    if (props()?.bar || checking()) return;
    cx.spawn(async (cx) => {
      const f = focused();
      const space = spaces().find((s) => s.id === f?.space) ?? spaces().find((s) => s.active);
      const cwd = f?.cwd || space?.folder || null;
      const args = ["run", "--bg", "--json", "--rm", "--no-parent", "--name", `orch-board-${Date.now() % 100000}`];
      if (space?.machine) args.push("--on", space.machine);
      if (cwd) args.push("--cwd", cwd);
      args.push("--", "sh", "-c", BOARD);
      let r;
      try {
        r = await hc(args);
      } catch (e) {
        r = { code: 1, stdout: "", stderr: String(e) };
      }
      let addr = null;
      try {
        addr = r.code === 0 ? JSON.parse(r.stdout).address : null;
      } catch {}
      if (!addr) {
        this.error = `Could not start orch board: ${(r.stderr || r.stdout || "no answer from hc").trim()}`;
        cx.notify();
        return;
      }
      openOverlay({
        kind: "dialog",
        width: 0.9,
        height: 0.85,
        layout: {
          type: "column",
          children: [
            { type: "block", size: { px: 28 }, content: { mod: "orch-board", props: { bar: true, terminal: addr } } },
            { type: "block", content: { terminal: addr } },
          ],
        },
      });
      run("pane.focus", { terminal: addr });
      closeOverlay(props()?.overlay);
    });
  }

  async close(_cx) {
    const p = props() ?? {};
    if (p.bar && p.terminal) run("terminal.kill", { terminal: p.terminal });
  }

  render(_cx) {
    const t = theme();
    const p = props() ?? {};
    if (p.bar) {
      return h_flex()
        .id("orch-board-bar")
        .size_full()
        .px(12)
        .gap(8)
        .items_center()
        .bg(t.surface)
        .border_b(1)
        .border_color(t.border)
        .text_size(12)
        .child(div().font_semibold().text_color(t.foreground).child("orch board"))
        .child(div().text_color(t.dim).child("q closes"))
        .child(div().flex_1())
        .child(
          div()
            .id("orch-board-close")
            .px(8)
            .py(2)
            .rounded(5)
            .text_color(t.muted)
            .cursor_pointer()
            .hover((s) => s.bg(t.hover).text_color(t.foreground))
            .on_click(() => closeOverlay(p.overlay))
            .child("✕"),
        );
    }
    return v_flex()
      .id("orch-board-open")
      .size_full()
      .p(18)
      .gap(8)
      .bg(t.popover)
      .text_size(13)
      .child(div().text_size(15).font_semibold().text_color(t.foreground).child("orch board"))
      .child(div().text_color(this.error ? t.blocked ?? t.foreground : t.muted).child(this.error ?? "Starting the board…"))
      .when(Boolean(this.error), (el) =>
        el.child(div().text_color(t.dim).child("Check that orch is installed (`orch --version` in a terminal here), then try again.")),
      );
  }
}
