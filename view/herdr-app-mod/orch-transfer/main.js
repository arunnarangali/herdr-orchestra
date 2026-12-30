// The herdr-orchestra context transfer TUI in the Herdr desktop app (herdr-app). Installed by `orch view app link`.
// Command palette: "orch: context transfer" (mod.open). Starts `orch transfer` in a herdr-core terminal overlay.
// `q` in the TUI, completing a transfer, or ✕ closes it. Terminal Herdr uses ../herdr-plugin (prefix+t).

import { View, div } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { hc, run, props, focused, spaces, theme, openOverlay, closeOverlay, checking } from "herdr";

const TRANSFER = 'if command -v orch >/dev/null 2>&1; then orch transfer; else "$HOME/.local/bin/orch" transfer; fi; code=$?; if [ "$code" -ne 0 ]; then printf "\\norch transfer exited (%s). Press Enter to close." "$code"; read _ 2>/dev/null || sleep 15; fi';

export default class OrchTransfer extends View {
  init(_props, cx) {
    this.error = null;
    if (props()?.bar || checking()) return;
    cx.spawn(async (cx) => {
      const f = focused();
      const space = spaces().find((s) => s.id === f?.space) ?? spaces().find((s) => s.active);
      const cwd = f?.cwd || space?.folder || null;
      const args = ["run", "--bg", "--json", "--rm", "--no-parent", "--name", `orch-transfer-${Date.now() % 100000}`];
      if (space?.machine) args.push("--on", space.machine);
      if (cwd) args.push("--cwd", cwd);
      args.push("--", "sh", "-c", TRANSFER);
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
        this.error = `Could not start orch transfer: ${(r.stderr || r.stdout || "no answer from hc").trim()}`;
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
            { type: "block", size: { px: 28 }, content: { mod: "orch-transfer", props: { bar: true, terminal: addr } } },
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
        .id("orch-transfer-bar")
        .size_full()
        .px(12)
        .gap(8)
        .items_center()
        .bg(t.surface)
        .border_b(1)
        .border_color(t.border)
        .text_size(12)
        .child(div().font_semibold().text_color(t.foreground).child("orch transfer"))
        .child(div().text_color(t.dim).child("q closes"))
        .child(div().flex_1())
        .child(
          div()
            .id("orch-transfer-close")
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
      .id("orch-transfer-open")
      .size_full()
      .p(18)
      .gap(8)
      .bg(t.popover)
      .text_size(13)
      .child(div().text_size(15).font_semibold().text_color(t.foreground).child("orch transfer"))
      .child(div().text_color(this.error ? t.blocked ?? t.foreground : t.muted).child(this.error ?? "Starting context transfer…"))
      .when(Boolean(this.error), (el) =>
        el.child(div().text_color(t.dim).child("Check that orch is installed (`orch --version` in a terminal here), then try again.")),
      );
  }
}
