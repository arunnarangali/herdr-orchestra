# herdr-orchestra design system

The look of the website and the docs. Every value lives in `src/styles/tokens.css`; this file says what each one is for. Change the token, not the page.

The idea: plain and honest, like a well made tool's manual. Off-white paper, near-black ink, one classic link blue, 1px lines, the visitor's own fonts. Nothing on the page tries to look clever.

## Rules

1. **No web fonts.** Text uses the system font (San Francisco on a Mac, Segoe UI on Windows, Roboto or Noto on Linux). Code and terminal text use the system monospace font. No Inter, no JetBrains Mono, no display serif.
2. **One accent.** Link blue is for links, the main button and the lead. Green is for coders and pass, brown for the reviewer, red for fail. Nothing else has a hue.
3. **Flat.** Corners are 2px at most. Borders are 1px. No shadows, glows, blur or gradients.
4. **Plain labels.** Small labels are normal sentence case, never letter-spaced capitals, and carry no `//`, `>`, `$` or `_` decorations. Home page sections are numbered `1.`, `2.` by a CSS counter, so moving a section renumbers it.
5. **Plain words.** Full sentences, one idea each. Links are underlined. Example: "The lead writes the plan and picks a model for each step."
6. **Quiet motion.** Transitions are 150ms or less. Nothing loops or blinks by itself. Timers use tabular numbers.
7. **Two themes, one set.** Dark is the default. Light is the same tokens with darker inks, picked with the sun button (it follows you into the docs).

## Color

| Token | Light | Dark (default) | Use |
|---|---|---|---|
| `--bg` | `#f7f7f5` | `#141414` | page |
| `--surface` | `#ffffff` | `#1c1c1c` | cards, install box, diagrams |
| `--surface-2` | `#efefec` | `#242423` | inline code, small fills |
| `--line` | `#d6d6d1` | `#333331` | every border and rule |
| `--line-strong` | `#b9b9b2` | `#4a4a47` | buttons, diagram boxes |
| `--text`, `--heading` | `#151515` | `#e9e9e6` | body text, headings |
| `--muted` | `#55554f` | `#a3a39c` | second lines, ledes |
| `--faint` | `#76766f` | `#85857e` | captions, section numbers |
| `--accent` = `--lead` | `#1f4fd1` | `#7ea2ff` | links, main button, the lead |
| `--coder` = `--good` | `#1e7a3c` | `#6cc58a` | coders, pass, merged |
| `--reviewer` | `#7a4a12` | `#d9a066` | the reviewer |
| `--bad` | `#b42318` | `#f07a6e` | fail, blocker |

Terminal windows (`--term-*`) stay dark in both themes, like a real terminal, with the dark-theme role colors.

## Type

| Token | Value | Use |
|---|---|---|
| `--font-sans` | system UI stack | everything that is not code |
| `--font-mono` | system monospace stack | code, commands, terminal windows |
| `--h1` | 34 to 48px, bold | one per page |
| `--h2` | 24 to 30px, bold | section titles, numbered `1.`, `2.` by CSS |
| `--h3` | 17px, bold | card titles |
| `--text-lg` | 18px | the lede under a title |
| `--text-base` | 16px | body |
| `--text-sm` | 14px | labels, notes, captions |

Line height is 1.6 for text and 1.15 for headings.

## Logo

`src/assets/mark.svg` / `public/logo-dark.svg` (dark theme) and `mark-light.svg` / `logo-light.svg` (light theme, a white tile with a 1px line): a tile holding a Herdr window, the tall lead pane in `--accent` blue, a coder pane in green and a reviewer pane in brown. Keep it flat, with no shadow. `public/favicon.svg` switches between the two by the browser's own light or dark setting.

## Space and layout

A 4px scale: `--s1` 4, `--s2` 8, `--s3` 12, `--s4` 16, `--s5` 24, `--s6` 32, `--s7` 48, `--s8` 72. Sections are `--s8` (72px) apart with a 1px rule between them. The frame is `--frame` (1160px) wide with 20px sides; text runs at most `--copy` (650px).

## Components

All in `src/styles/site.css` unless named.

- **Header:** logo and name left, plain links right, the current page underlined in blue.
- **Button** (`.btn`): 1px outline, no fill. `.btn.primary` is filled link blue with white text.
- **Install box** (`.install`): one line of monospace with a Copy button.
- **Section** (`section` + `.section-head`): small label, numbered title, lede.
- **Card** (`.card`): white box with a 1px line. `.link-card` makes the whole card a link. `.role` adds a 2px top line in the role's color.
- **Diagram** (`.diagram`, `.dg` classes): 1px boxes and 1.5px lines in the line colors, labels in the system font.
- **Terminal** (`.term`, `HerdrMock`, `RunExplainer`): dark window, monospace, controls are small outline buttons.
- **Table** (`.table-wrap`): 1px rules, plain bold header row.
- **Docs:** `src/styles/starlight.css` maps the same tokens onto Starlight.

## Checking a change

```bash
cd site
npm run build
npx astro check   # needs: npm i --no-save @astrojs/check typescript
```

Then look at the home page, How it works and one docs page, in both themes, on a desktop width and a phone width.
