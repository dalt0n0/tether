---
name: Tether
description: An as-built one-line diagram of an AI agent's work on a client's Windows server, on a blue-black drawing sheet.
colors:
  ground: "#0d1114"
  rail: "#0a0d10"
  sheet: "#151b20"
  sheet-2: "#1a2127"
  overlay: "#1c242b"
  rule: "#222b32"
  rule-2: "#2e3942"
  rule-3: "#3d4a55"
  wire: "#5d6b76"
  ink: "#e6edf1"
  ink-2: "#b1bec7"
  ink-3: "#85939d"
  teal: "#4fb8a0"
  teal-ink: "#06201a"
  teal-wash: "#12231f"
  amber: "#e0a23a"
  amber-ink: "#1d1406"
  amber-wash: "#1d1810"
  amber-text: "#f0c47a"
  red: "#e5534b"
  red-wash: "#221415"
  red-text: "#f29a94"
  blue: "#7fb2e0"
  blue-wash: "#132029"
typography:
  headline:
    fontFamily: "Public Sans Variable, Segoe UI, system-ui, sans-serif"
    fontSize: "20px"
    fontWeight: 650
    lineHeight: "28px"
    letterSpacing: "-0.01em"
  section:
    fontFamily: "Public Sans Variable, Segoe UI, system-ui, sans-serif"
    fontSize: "17px"
    fontWeight: 650
    lineHeight: "24px"
  title:
    fontFamily: "Public Sans Variable, Segoe UI, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 650
    lineHeight: "22px"
  field-value:
    fontFamily: "Public Sans Variable, Segoe UI, system-ui, sans-serif"
    fontSize: "20px"
    fontWeight: 600
    lineHeight: "28px"
    fontFeature: "tnum"
  prompt:
    fontFamily: "Public Sans Variable, Segoe UI, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 550
    lineHeight: "23px"
  body:
    fontFamily: "Public Sans Variable, Segoe UI, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: "20px"
  body-reading:
    fontFamily: "Public Sans Variable, Segoe UI, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: "22px"
  small:
    fontFamily: "Public Sans Variable, Segoe UI, system-ui, sans-serif"
    fontSize: "12.5px"
    fontWeight: 400
    lineHeight: "18px"
  label:
    fontFamily: "Public Sans Variable, Segoe UI, system-ui, sans-serif"
    fontSize: "11px"
    fontWeight: 600
    lineHeight: "14px"
    letterSpacing: "0.07em"
  mono:
    fontFamily: "JetBrains Mono Variable, Cascadia Mono, Consolas, monospace"
    fontSize: "12.5px"
    fontWeight: 400
    lineHeight: "19px"
    fontFeature: "tnum"
  mono-meta:
    fontFamily: "JetBrains Mono Variable, Cascadia Mono, Consolas, monospace"
    fontSize: "11.5px"
    fontWeight: 400
    lineHeight: "20px"
rounded:
  r: "4px"
  node: "2px"
  dot: "50%"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "20px"
  2xl: "24px"
  3xl: "32px"
  gutter: "48px"
components:
  button:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.r}"
    padding: "0 12px"
    height: "32px"
  button-hover:
    backgroundColor: "{colors.sheet-2}"
  button-active:
    backgroundColor: "{colors.overlay}"
  button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.ground}"
    rounded: "{rounded.r}"
    padding: "0 12px"
    height: "32px"
  button-approve:
    backgroundColor: "{colors.amber}"
    textColor: "{colors.amber-ink}"
    rounded: "{rounded.r}"
    padding: "0 12px"
    height: "32px"
  button-danger:
    backgroundColor: "transparent"
    textColor: "{colors.red-text}"
    rounded: "{rounded.r}"
    padding: "0 12px"
    height: "32px"
  button-danger-hover:
    backgroundColor: "{colors.red-wash}"
  button-ghost:
    backgroundColor: "transparent"
    textColor: "{colors.ink-2}"
    rounded: "{rounded.r}"
    height: "32px"
  button-small:
    padding: "0 9px"
    height: "26px"
  input:
    backgroundColor: "{colors.ground}"
    textColor: "{colors.ink}"
    rounded: "{rounded.r}"
    padding: "7px 10px"
  card:
    backgroundColor: "{colors.sheet}"
    rounded: "{rounded.r}"
    padding: "16px 18px"
  step-row:
    textColor: "{colors.ink}"
    typography: "{typography.body}"
  title-block-field:
    backgroundColor: "{colors.sheet}"
    typography: "{typography.field-value}"
    padding: "10px 18px"
  mode-approve-on:
    backgroundColor: "{colors.amber}"
    textColor: "{colors.amber-ink}"
    height: "28px"
    padding: "0 11px"
  approval-card:
    backgroundColor: "{colors.amber-wash}"
    textColor: "{colors.ink}"
    rounded: "{rounded.r}"
    padding: "16px 18px"
  approval-card-critical:
    backgroundColor: "{colors.red-wash}"
  navlink:
    textColor: "{colors.ink-2}"
    rounded: "{rounded.r}"
    padding: "0 10px"
    height: "32px"
  navlink-active:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
  overlay:
    backgroundColor: "{colors.overlay}"
    rounded: "{rounded.r}"
    padding: "20px 22px"
---

# Design System: Tether

## Overview
**Creative North Star: "The As-Built One-Line"**

Tether draws an agent's work the way an electrician draws an as-built one-line diagram: one conductor, every step a node hanging on it, state shown by which segments are energized. The ground is a blue-black drawing sheet; text and lines are porcelain ink; three signal colors each carry exactly one meaning. The engineer reads a run top to bottom along the bus, sees at once what is live, what is waiting on them and what broke, decides, and leaves a trail they trust.

The system is quiet and technical without costume. It is built for long, low-light shifts on a second monitor beside an RMM and a PSA: everything is flat ply on ply, separated by 1px rules, with hierarchy carried by type size and weight rather than by color or depth. It refuses the category default of grey panels, a single indigo accent and rounded chat bubbles, and it refuses hacker-terminal theatre: monospace is for commands and numbers, never for mood.

The world is "Line drawing" (seed d84ee09daf304aa0). Its devices are the drawing's own: the vertical bus, node shapes, the open switch, the title block with ruled fields, and the conductor-through-terminal mark.

**Key Characteristics:**
- One 2px vertical bus in a 48px gutter; every transcript step is a node on it.
- Teal is energized, amber waits on a person, red is a fault, blue is a link or focus.
- Three plies (ground, sheet, overlay); the only drop shadow belongs to the overlay.
- 4px corners, 1px rules, square-ish forms.
- Public Sans for everything; JetBrains Mono only for commands, code, output, IDs and numbers.

## Colors
A near-black blue sheet, cool porcelain ink in three strengths, and a fixed three-signal ramp (teal, amber, red) plus blue for navigation and focus.

### Primary
- **Energized Teal** (#4fb8a0): live, running, connected. The lit segment of the bus, the running node (filled, pulsing), read and change node outlines, live-session line segments and their terminal dots (pulsing when busy), connected status dots, the live-conversation dot, the active tab underline and the active nav icon. Washes to **Teal Wash** (#12231f) behind pressed toggles and selected menu rows.
- **Switch Amber** (#e0a23a): a person is needed. The Approve button, the Approve mode when on, the open-switch node and its swung blade, and the 1px border of the approval card and of the Needs you group over **Amber Wash** (#1d1810). Text on amber is **Amber Ink** (#1d1406); amber as text on dark is **Amber Text** (#f0c47a).
- **Fault Red** (#e5534b): a fault or a protected action. The fault node (with the bus drawn broken beneath it), the border of a protected command's approval card over **Red Wash** (#221415), the Auto mode when on (inset red rule), failed commands in charts. Red as text is **Red Text** (#f29a94).

### Secondary
- **Drawing Blue** (#7fb2e0): links, the focus outline, the input focus border, and the diamond node for outside tools (MCP and web). Never a fill for an action.

### Neutral
- **Ground** (#0d1114): the drawing sheet behind everything; also the field color of inputs and segmented controls.
- **Rail** (#0a0d10): the left rail and the phone top bar, one step darker than ground.
- **Sheet** (#151b20) and **Sheet 2** (#1a2127): cards, title blocks, code blocks, hover and selected rows.
- **Overlay** (#1c242b): modals, menus, the command palette, chart tooltips.
- **Rules** (#222b32, #2e3942, #3d4a55): dividers, control borders, hover borders, in that order of strength.
- **Wire** (#5d6b76): the unlit bus.
- **Porcelain Ink** (#e6edf1), **Ink 2** (#b1bec7), **Ink 3** (#85939d): primary text, secondary text, labels and metadata.

### Named Rules
**The One Meaning Rule.** Each signal color carries one meaning across the product: teal is energized (live, running, and the circuit you are on: the active tab and nav icon), amber waits on a person, red is a fault, blue is a link or focus. If a colored element cannot be read as one of those four statements, it is neutral ink.

**The Amber Is Owed Rule.** Amber appears only where a person's decision is pending: the Approve button, the Approve mode, the open switch, the approval card and the Needs you group. A setting that is off, a missing second factor or a stopped command is neutral. In charts amber and red come last in the palette, and red means failed.

**The Lit Path Rule.** While a run is active, the bus is teal from the top down to the first step waiting on a person, or to the running step; everything after it is wire grey. When the run is idle, the whole bus is wire.

## Typography
**Sans:** Public Sans Variable (fallback Segoe UI, system-ui), self-hosted. A plain, civic grotesque with variable weights; hierarchy uses 400, 500, 550, 600, 650 and 700.
**Mono:** JetBrains Mono Variable (fallback Cascadia Mono, Consolas), self-hosted. Commands, code, tool output, durations, IDs and keyboard keys only.

### Hierarchy
- **Headline** (650, 20px/28px, -0.01em): page titles.
- **Section** (650, 17px/24px): h2 section heads; 22px/30px only for the empty-chat greeting.
- **Title** (650, 18px/25px): the chat title, on up to two lines (16px/22px on phones).
- **Field Value** (600, 20px/28px, tabular figures): values in dashboard title blocks.
- **Prompt** (550, 15px/23px, pure white, 74ch): the engineer's own message on the bus, set in a shaded box (sheet-2 fill, rule-3 border, 4px corners, 10px 14px padding) so each turn visibly starts with the person's words. It is the only bus step in a box.
- **Body** (400, 14px/20px): default UI text. **Body Reading** (14px/22px, 76ch) for agent prose.
- **Small** (12.5px/18px): metadata, hints, form labels (500, Ink 2).
- **Label** (600, 11px/14px, 0.07em, uppercase, Ink 3): dashboard title-block fields and table headers. Sidebar groups, steps and cards use sentence case instead.
- **Mono** (12.5px/19px): code blocks, commands, output; 12px/18px in Ink 3 for the command under a step.

**The Mono Is Evidence Rule.** Monospace marks something the machine ran or measured: a command, its output, an ID. Durations are sans with tabular figures. Prose, headings and labels are never mono.

## Layout
- **Shell:** one 272px left rail on every page and a fluid main column. The rail holds, top to bottom: mark and New chat, the chat list (it scrolls), Connected servers, page links in two columns, footer. Below 900px it becomes a drawer (up to 300px) over a scrim, and a 48px rail-colored top bar appears with the number of chats waiting.
- **Chat:** header (title, then server, model, ticket and More on one line; mode control at the right), transcript, plan and waiting messages, composer. There is no second column.
- **Transcript:** 28px 32px 40px padding, run width capped at 940px; each step indents 48px, with the 2px bus at 23px and nodes centred on it. On phones the indent is 32px with the bus at 7px.
- **Pages:** 24px 32px 48px padding, 1360px max (880px narrow). Card grids use `auto-fill` with 320 to 440px minimums and 12px gaps.
- **Rhythm:** 4px base; observed steps 4, 8, 12, 16, 20, 24, 32, 48.
- **Breakpoints:** 900px (drawer, top bar, narrower gutter), 560px (the before/after table stacks into Now and After lines).

## Elevation & Depth
Depth is ply, not light. Ground, sheet and overlay are three tones; rules separate them. Rail sits one step below ground.

**Shadow Vocabulary**
- `0 6px 16px #0007`: the overlay ply only (modals, menus, the command palette, the phone nav drawer).
- `0 0 0 3px #7fb2e01f`: the blue focus halo on text inputs; a focus signal, not elevation.
- `inset 0 0 0 1px <color>`: a 1px rule drawn inside a segment (Auto red, Read-only teal, selected menu row); a rule, not a shadow.

**The Three Plies Rule.** Ground, sheet, overlay. Only the overlay casts a shadow, and only the one short drop above. Cards, title blocks and the approval card sit flat on 1px rules.

## Shapes
Square-ish forms with a single 4px corner on buttons, inputs, cards, title blocks, menus, modals and code blocks. Change and wait nodes are 2px-cornered squares; read, fault and running nodes are circles; outside-tool nodes are 12px squares rotated 45 degrees into diamonds. Status dots and live-session terminals are circles. All borders are 1px; the bus and the tab underline are 2px.

Icons are one stroke family: 24px grid, 1.7 stroke, round caps and joins, drawn in currentColor. The mark is a porcelain conductor line through a teal-outlined terminal block with a teal contact.

## Components

### Buttons
Flat, 32px tall, 4px corners, 13px/500 text, 0 12px padding.
- **Default:** sheet fill, rule-2 border, ink text; hover sheet-2 with rule-3 border; active overlay; disabled 45% opacity.
- **Primary:** porcelain ink fill with ground text (600); hover pure white. The ordinary affirmative action.
- **Approve:** amber fill, amber-ink text (650); hover #ecb24f. Only for approving a pending action.
- **Danger:** transparent with a dark red border and red text; hover red wash with red border.
- **Ghost:** transparent, Ink 2; hover sheet-2.
- **Small:** 26px tall, 0 9px, 12.5px text. **Pressed toggle:** teal border on teal wash.

### Inputs
Ground fill, rule-2 border, 4px corners, 7px 10px padding, teal caret. Hover rule-3; focus blue border plus the 3px blue halo; disabled 55%. Selects carry a drawn chevron in Ink 3. Checkboxes and radios use teal accent.

### Segmented control (mode)
Ground field, rule-2 border, 28px segments divided by 1px rules. Off segments Ink 2; on segment sheet-2. The mode control states its meaning: **Approve** on is an amber fill; **Auto** on is red wash with an inset red rule; **Read-only** on is teal wash with an inset teal rule.

### Title block (signature)
Dashboard summaries are drawing title blocks: a row of fields separated by 1px vertical rules, each an uppercase Label over a value. The chat header is not one: it is a title over a line of quiet menus.

### The bus (signature)
A 2px vertical line in a 48px gutter, wire grey by default, teal where lit. Node vocabulary:
- **Filled porcelain dot (10px):** the engineer's message.
- **Small Ink 2 dot (8px, no border):** agent prose (and rendered charts).
- **Teal circle (14px, 2px stroke):** a read.
- **Teal square (2px corners):** a change.
- **Blue diamond:** an MCP or web tool.
- **Filled teal circle, pulsing:** running.
- **Amber square on amber wash plus a 22px amber blade swung -38 degrees:** an open switch, a pending approval. The bus breaks below it.
- **Red circle on red wash:** a fault; the bus beneath it is drawn broken.
- **Small hollow rule-3 circle:** a notice.

A step row leads with what the step is for, in ink, with its state and duration in Ink 3 beside it and the command under it in dim mono, cut to one line. It names the server ("on SQL01") only when that is not the chat's own. Expanded, it shows the before/after table when the agent gave one, the code and the output (red text on error). Three or more reads in a row fold into one row: the count, the total time, and their purposes. Changes, faults and charts never fold.

### Approval card (signature)
A pending approval is a card on the bus, at the open switch it belongs to: amber wash inside a 1px amber border (red when the command is protected). In order: "Change on WEB02, waiting for you"; the purpose as a heading; a table of what changes, now and after; **To undo**, or a line saying the agent gave none; the exact command in a ground code block; who wrote what and why it was flagged; the buttons. The command is always visible, because the description is only the agent's claim. When the engineer edits the command, the agent's description is removed.

Buttons: Approve and run (amber), Preview, Edit; at the far right Deny… (danger, opens a reason field in place) and a ⋯ menu that holds "Allow every command in this chat" under a sentence on what it does. Nothing that widens access sits beside Approve. The composer below stays open, and says that a message approves nothing. When the card is scrolled out of view, an amber "Go to the decision" button brings it back; a card taller than the view is shown from its top.

### New chat
The chat is a draft until its first message is sent. A single connected server is already picked; several are offered as toggle buttons above the suggestions.

### Navigation
The rail is darker than ground. The **chat list** has groups with sentence-case headings: Needs you, Working, Today, Yesterday, Earlier. Needs you is an amber-bordered block, longest wait first; each row has the title (up to two lines), what the agent wants to do, the server and the waiting time. Other rows have the title, the server and the time, or the state with its dot. The open chat takes a sheet fill. A search field appears above six chats.

Page links are 32px, Ink 2 with Ink 3 icons; hover and active take a sheet fill, and the active icon turns teal. Connected servers are short teal line segments (16px, 2px) ending in an 8px terminal dot that pulses while the session is busy, with the minutes left or "busy". Tabs are 44px with a 2px teal underline on the active tab.

### Cards and pills
Cards are sheet on a 1px rule, 4px corners, 16px 18px padding; inset cards drop to ground. Pills are 20px, 11.5px/500, 1px tinted border with a leading 6px dot when colored.

### Overlay
Modals, menus and the command palette sit on overlay with a rule-2 border, 4px corners and the single drop shadow; modal scrim is #05070acc. Modals rise 6px over 0.2s on `cubic-bezier(.16, 1, .3, 1)`.

## Do's and Don'ts

### Do:
- **Do** draw every transcript step as a node on the 2px bus, using the shape that names what it did: circle read, square change, diamond outside tool, filled dot person, small dot agent prose.
- **Do** light the bus teal (#4fb8a0) from the top to the first open switch or the running step, and leave the rest wire (#5d6b76).
- **Do** put a pending approval on the bus at its open switch, with the exact command beside the agent's description of it.
- **Do** use the porcelain-ink primary button (#e6edf1 on #0d1114) for ordinary affirmative actions.
- **Do** separate plies with 1px rules and keep every corner at 4px.
- **Do** set commands, output, durations and IDs in JetBrains Mono; everything else in Public Sans.
- **Do** use title blocks (uppercase 11px label over value, vertical rules between fields) for dashboard summaries.

### Don't:
- **Don't** use amber for anything that is not waiting on a person: not for warnings, thresholds, settings that are off, highlights or decoration.
- **Don't** use teal as a general brand accent on static decoration; it means energized.
- **Don't** add drop shadows to cards, panels or the sheet; the overlay's `0 6px 16px #0007` is the only one.
- **Don't** round corners past 4px or draw chat bubbles.
- **Don't** set prose, headings or labels in monospace, or dress screens as a hacker terminal.
- **Don't** put the uppercase label above a headline as a decorative kicker; it names a field or a group.
- **Don't** use a filled blue button; blue is for links and focus.
- **Don't** put an action that widens access beside Approve and run.
