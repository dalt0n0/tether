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
  title-block-field:
    backgroundColor: "{colors.sheet}"
    typography: "{typography.field-value}"
    padding: "10px 18px"
  mode-approve-on:
    backgroundColor: "{colors.amber}"
    textColor: "{colors.amber-ink}"
    height: "28px"
    padding: "0 11px"
  decision-panel:
    backgroundColor: "{colors.amber-wash}"
    textColor: "{colors.ink}"
    padding: "14px 32px 16px"
  decision-panel-critical:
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
- **Switch Amber** (#e0a23a): a person is needed. The Approve button, the Approve mode when on, the open-switch node and its swung blade, and the 1px top rule of the decision panel over **Amber Wash** (#1d1810). Text on amber is **Amber Ink** (#1d1406); amber as text on dark is **Amber Text** (#f0c47a).
- **Fault Red** (#e5534b): a fault or a protected action. The fault node (with the bus drawn broken beneath it), the critical decision panel's top rule over **Red Wash** (#221415), the Auto mode when on (inset red rule). Red as text is **Red Text** (#f29a94).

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

**The Amber Is Owed Rule.** Amber appears only where a person's decision is pending: the Approve button, the Approve mode, the open switch and the decision panel. A screen with no pending approval and no Approve mode selected shows no amber fill.

**The Lit Path Rule.** While a run is active, the bus is teal from the top down to the first step waiting on a person, or to the running step; everything after it is wire grey. When the run is idle, the whole bus is wire.

## Typography
**Sans:** Public Sans Variable (fallback Segoe UI, system-ui), self-hosted. A plain, civic grotesque with variable weights; hierarchy uses 400, 500, 550, 600, 650 and 700.
**Mono:** JetBrains Mono Variable (fallback Cascadia Mono, Consolas), self-hosted. Commands, code, tool output, durations, IDs and keyboard keys only.

### Hierarchy
- **Headline** (650, 20px/28px, -0.01em): page titles.
- **Section** (650, 17px/24px): h2 section heads; 22px/30px only for the empty-chat greeting.
- **Title** (650, 16px/22px): the chat title in the title block (15px on phones).
- **Field Value** (600, 20px/28px, tabular figures): values in dashboard title blocks.
- **Prompt** (550, 15px/23px, pure white, 74ch): the engineer's own message on the bus, set in a shaded box (sheet-2 fill, rule-3 border, 4px corners, 10px 14px padding) so each turn visibly starts with the person's words. It is the only bus step in a box.
- **Body** (400, 14px/20px): default UI text. **Body Reading** (14px/22px, 76ch) for agent prose.
- **Small** (12.5px/18px): metadata, hints, form labels (500, Ink 2).
- **Label** (600, 11px/14px, 0.07em, uppercase, Ink 3): title-block field names (Server, Model, Mode), table headers, menu groups, the actor line on each step, the Live sessions group.
- **Mono** (12.5px/19px): code blocks, commands, output. **Mono Meta** (11.5px/20px, Ink 3): durations and tool metadata.

**The Mono Is Evidence Rule.** Monospace marks something the machine ran or measured: a command, its output, a duration, an ID. Prose, headings and labels are never mono.

## Layout
- **Shell:** a 216px left rail (mark, nav, live sessions, footer) and a fluid main column. Below 900px the rail becomes a 264px fixed drawer over a scrim, and a 48px rail-colored top bar appears.
- **Chat:** a 288px conversation list (240px under 1100px; hidden behind a "Chats" toggle under 900px), then the chat column: title-block header (min 60px), transcript, and composer or decision panel.
- **Transcript:** 28px 32px 40px padding, run width capped at 940px; each step indents 48px, with the 2px bus at 23px and nodes centred on it; 18px between steps. The decision panel widens to 1120px.
- **Pages:** 24px 32px 48px padding, 1360px max (880px narrow). Card grids use `auto-fill` with 320 to 440px minimums and 12px gaps.
- **Rhythm:** 4px base; observed steps 4, 8, 12, 16, 20, 24, 32, 48.
- **Breakpoints:** 1100px (tighter chat head, button text hidden), 900px (phone layout).

## Elevation & Depth
Depth is ply, not light. Ground, sheet and overlay are three tones; rules separate them. Rail sits one step below ground.

**Shadow Vocabulary**
- `0 6px 16px #0007`: the overlay ply only (modals, menus, the command palette, the phone nav drawer).
- `0 0 0 3px #7fb2e01f`: the blue focus halo on text inputs; a focus signal, not elevation.
- `inset 0 0 0 1px <color>`: a 1px rule drawn inside a segment (Auto red, Read-only teal, selected menu row); a rule, not a shadow.

**The Three Plies Rule.** Ground, sheet, overlay. Only the overlay casts a shadow, and only the one short drop above. Cards, title blocks and panels sit flat on 1px rules.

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
The chat header and dashboard summaries are drawing title blocks: a row of fields separated by 1px vertical rules, each an uppercase Label over a value. In chat: title | Server | Model | Mode | tools. On phones the title spans the top row and the fields wrap beneath it.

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

Each tool step carries an uppercase actor line (tool and target), a clickable mono command row with a chevron, and mono metadata; expanded, it shows purpose, code and output (output in red text on error).

### Decision panel (signature)
A pending approval sits directly above the composer, which stays usable (a message never approves): 1px amber top rule over amber wash (red rule and red wash when the command is protected). It states "Waiting for your approval", the tool and target, a risk pill, the purpose, the exact command in a ground code block, why it was flagged, then Approve and run (amber), Edit first, Allow every command, and a note field with Deny (danger). The plan above it folds to one line while a decision is pending; messages waiting for the agent are listed between the plan and the panel.

### Navigation
The rail is darker than ground. Nav links are 32px rows, Ink 2 with Ink 3 icons; hover and active take a sheet fill, and the active icon turns teal. Live sessions are short teal line segments (16px, 2px) ending in an 8px terminal dot that pulses while the session is busy, with a mono idle countdown or "busy". Tabs are 44px with a 2px teal underline on the active tab.

### Cards and pills
Cards are sheet on a 1px rule, 4px corners, 16px 18px padding; inset cards drop to ground. Pills are 20px, 11.5px/500, 1px tinted border with a leading 6px dot when colored.

### Overlay
Modals, menus and the command palette sit on overlay with a rule-2 border, 4px corners and the single drop shadow; modal scrim is #05070acc. Modals rise 6px over 0.2s on `cubic-bezier(.16, 1, .3, 1)`.

## Do's and Don'ts

### Do:
- **Do** draw every transcript step as a node on the 2px bus, using the shape that names what it did: circle read, square change, diamond outside tool, filled dot person, small dot agent prose.
- **Do** light the bus teal (#4fb8a0) from the top to the first open switch or the running step, and leave the rest wire (#5d6b76).
- **Do** put a pending approval in the decision panel directly above the composer, with an amber (#e0a23a) top rule and the amber Approve button.
- **Do** use the porcelain-ink primary button (#e6edf1 on #0d1114) for ordinary affirmative actions.
- **Do** separate plies with 1px rules and keep every corner at 4px.
- **Do** set commands, output, durations and IDs in JetBrains Mono; everything else in Public Sans.
- **Do** use title blocks (uppercase 11px label over value, vertical rules between fields) for headers that summarize state.

### Don't:
- **Don't** use amber for anything that is not waiting on a person: not for warnings, thresholds, highlights or decoration.
- **Don't** use teal as a general brand accent on static decoration; it means energized.
- **Don't** add drop shadows to cards, panels or the sheet; the overlay's `0 6px 16px #0007` is the only one.
- **Don't** round corners past 4px or draw chat bubbles.
- **Don't** set prose, headings or labels in monospace, or dress screens as a hacker terminal.
- **Don't** put the uppercase label above a headline as a decorative kicker; it names a field or a group.
- **Don't** use a filled blue button; blue is for links and focus.
