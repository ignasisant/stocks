/**
 * The app's icons, inline.
 *
 * No icon font. Nothing in this app's documents loads Material Symbols — a
 * `<span class="material-symbols-rounded">home</span>` here would print the
 * literal word "home" in the rail. Loading the font for eight glyphs costs a
 * request and a flash of unstyled text on every cold visit, which is the same
 * trade the ticker page already declined.
 *
 * Two sets. `LINES` are the menu's glyphs, drawn as 2px outlines with round
 * ends — the app-wide prototype's set, lighter beside a label than a filled
 * shape. A name there wins over `PATHS`, so the same glyph is an outline
 * wherever it appears. `PATHS` are Material Symbols, traced at 24px and
 * simplified, for everything else. `currentColor` either way, so a nav item's
 * own colour carries into the glyph and the design tokens stay the only place a
 * colour is decided.
 */

const LINES: Record<string, string> = {
  home: "M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z",
  wb_sunny:
    "M8 12a4 4 0 1 0 8 0 4 4 0 1 0-8 0M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4",
  pie_chart: "M21 12a9 9 0 1 1-9-9v9zM15 3.5A9 9 0 0 1 20.5 9H15z",
  swap_vert: "M7 4v16M7 4 3 8M7 4l4 4M17 20V4M17 20l-4-4M17 20l4-4",
  upload_file: "M12 15V4M7 9l5-5 5 5M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4",
  query_stats: "M5 20V10M12 20V4M19 20v-7",
  visibility:
    "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12zM9 12a3 3 0 1 0 6 0 3 3 0 1 0-6 0",
  // Amounts hidden: the same eye, struck through.
  visibility_off:
    "M9.9 5.2A9.6 9.6 0 0 1 12 5c6.5 0 10 7 10 7a17 17 0 0 1-3.2 4.1M6.3 6.6C3.5 8.5 2 12 2 12s3.5 7 10 7a9.7 9.7 0 0 0 4.7-1.2M10 10a3 3 0 0 0 4.1 4.1M3.5 3.5l17 17",
  speed: "M4 18a8 8 0 1 1 16 0M12 18l4-6",
  donut_small: "M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M12 3v9l6.4 6.4",
  calendar_month:
    "M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2zM3 10h18M8 3v4M16 3v4",
  school: "M2 9l10-5 10 5-10 5zM6 11v5c3 2 9 2 12 0v-5",
  account_circle: "M8 8a4 4 0 1 0 8 0 4 4 0 1 0-8 0M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6",
  account_balance: "M3 10l9-6 9 6M5 10v8M10 10v8M14 10v8M19 10v8M3 21h18",
  // The start card's plan and notifications nodes: a name with no path draws
  // nothing, and those two steps were empty circles.
  flag: "M5 21V4M5 4h11l-2 4 2 4H5",
  // Shared with me: two people, the second behind the first.
  group:
    "M3 20c.8-3.2 3-5 6-5s5.2 1.8 6 5M5.5 8a3.5 3.5 0 1 0 7 0 3.5 3.5 0 1 0-7 0M16 5.2a3.5 3.5 0 0 1 0 6.6M18 15.3c1.7.6 3 2.2 3.7 4.7",
  notifications: "M6 17v-6a6 6 0 0 1 12 0v6M4 17h16M10 20.5a2 2 0 0 0 4 0",
  menu: "M4 6h16M4 12h16M4 18h16",
  side_panel:
    "M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM9 4v16",
  chat_bubble: "M4 5h16v11H9l-5 4z",
  // Profile's MCP tab sits beside the menu's glyphs, so it wears their line.
  power: "M12 22v-5M9 8V2M15 8V2M6 8h12v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4z",
  more_horiz:
    "M3.4 12a1.6 1.6 0 1 0 3.2 0 1.6 1.6 0 1 0-3.2 0M10.4 12a1.6 1.6 0 1 0 3.2 0 1.6 1.6 0 1 0-3.2 0M17.4 12a1.6 1.6 0 1 0 3.2 0 1.6 1.6 0 1 0-3.2 0",
};

const PATHS: Record<string, string> = {
  home: "M4 21V10l8-6 8 6v11h-6v-6h-4v6H4z",
  account_balance:
    "M4 10v7h3v-7H4zm6 0v7h3v-7h-3zM2 22h19v-3H2v3zm14-12v7h3v-7h-3zm-4.5-9L2 6v2h19V6l-9.5-5z",
  pie_chart:
    "M11 3.06V11H3.06A9 9 0 0 1 11 3.06zM13 3.06A9 9 0 0 1 20.94 11H13V3.06zM3.06 13H12l6.31 6.31A9 9 0 0 1 3.06 13z",
  speed:
    "M12 4a9 9 0 0 1 7.79 13.5H4.21A9 9 0 0 1 12 4zm.7 5.3-3.4 5.1a1 1 0 0 0 1.4 1.4l5.1-3.4a.5.5 0 0 0-.6-.8l-2.5 1.7z",
  donut_small:
    "M11 3.06A9 9 0 0 0 3.06 11H8a4 4 0 0 1 3-3.87V3.06zM13 3.06v4.07A4 4 0 0 1 16 11h4.94A9 9 0 0 0 13 3.06zM3.06 13A9 9 0 0 0 11 20.94V16a4 4 0 0 1-3-3H3.06zM16 13a4 4 0 0 1-3 3v4.94A9 9 0 0 0 20.94 13H16z",
  calendar_month:
    "M7 2v2h10V2h2v2h1a2 2 0 0 1 2 2v13a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h1V2h2zM4 9v10h16V9H4zm3 2h3v3H7v-3z",
  upload_file:
    "M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9l-7-7zm-1 2 6 6h-6V4zm-1 8 3.5 3.5-1.4 1.4-1.1-1.1V20h-2v-4.2l-1.1 1.1L7.5 15.5 11 12z",
  account_circle:
    "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm0 4a3 3 0 1 1 0 6 3 3 0 0 1 0-6zm0 14a7.9 7.9 0 0 1-5.6-2.3c.6-1.9 3-3 5.6-3s5 1.1 5.6 3A7.9 7.9 0 0 1 12 20z",
  query_stats: "M4 20V10h3v10H4zm6.5 0V4h3v16h-3zM17 20v-7h3v7h-3z",
  show_chart: "M3.5 18.49l6-6.01 4 4L22 6.92l-1.41-1.41-7.09 7.97-4-4L2 16.99z",
  filter_list: "M10 18v-2h4v2h-4zm-4-5v-2h12v2H6zM3 8V6h18v2H3z",
  swap_vert: "M16 17.01V10h-2v7.01h-3L15 21l4-3.99h-3zM9 3 5 6.99h3V14h2V6.99h3L9 3z",
  spark:
    "M12 2l1.8 4.9L18.7 8.7l-4.9 1.8L12 15.4l-1.8-4.9L5.3 8.7l4.9-1.8L12 2zm5.5 11l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8.8-2.2zM6 14l.7 1.9 1.9.7-1.9.7L6 19.2l-.7-1.9-1.9-.7 1.9-.7L6 14z",
  menu: "M3 6h18v2H3V6zm0 5h18v2H3v-2zm0 5h18v2H3v-2z",
  drag_indicator:
    "M9 4a2 2 0 1 0 0 4 2 2 0 0 0 0-4zm6 0a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM9 10a2 2 0 1 0 0 4 2 2 0 0 0 0-4zm6 0a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM9 16a2 2 0 1 0 0 4 2 2 0 0 0 0-4zm6 0a2 2 0 1 0 0 4 2 2 0 0 0 0-4z",
  arrow_upward: "M11 20V7.8l-5.6 5.6L4 12l8-8 8 8-1.4 1.4L13 7.8V20h-2z",
  arrow_downward: "M11 4v12.2l-5.6-5.6L4 12l8 8 8-8-1.4-1.4-5.6 5.6V4h-2z",
  add: "M11 19v-6H5v-2h6V5h2v6h6v2h-6v6h-2z",
  check: "M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4L9 16.2z",
  lock: "M6 22a2 2 0 0 1-2-2V10a2 2 0 0 1 2-2h1V6a5 5 0 0 1 10 0v2h1a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H6zm6-5a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM9 8h6V6a3 3 0 0 0-6 0v2z",
  auto_awesome:
    "M19 9l1.25-2.75L23 5l-2.75-1.25L19 1l-1.25 2.75L15 5l2.75 1.25L19 9zm-7.5.5L9 4 6.5 9.5 1 12l5.5 2.5L9 20l2.5-5.5L18 12l-5.5-2.5zM19 15l-1.25 2.75L15 19l2.75 1.25L19 23l1.25-2.75L23 19l-2.75-1.25L19 15z",
  forum:
    "M21 6h-2v9H6v2a1 1 0 0 0 1 1h11l4 4V7a1 1 0 0 0-1-1zm-4 6V3a1 1 0 0 0-1-1H3a1 1 0 0 0-1 1v14l4-4h10a1 1 0 0 0 1-1z",
  wb_sunny:
    "M6.76 4.84 4.96 3.05 3.55 4.46l1.79 1.79 1.42-1.41zM4 10.5H1v2h3v-2zm9-9.95h-2V3.5h2V.55zm7.45 3.91-1.41-1.41-1.79 1.79 1.41 1.41 1.79-1.79zm-3.21 13.7 1.79 1.8 1.41-1.41-1.8-1.79-1.4 1.4zM20 10.5v2h3v-2h-3zm-8-5a6 6 0 1 0 0 12 6 6 0 0 0 0-12zm-1 16.95h2V19.5h-2v2.95zm-7.45-3.91 1.41 1.41 1.79-1.8-1.41-1.41-1.79 1.8z",
  lightbulb:
    "M9 21a1 1 0 0 0 1 1h4a1 1 0 0 0 1-1v-1H9v1zm3-19a7 7 0 0 0-4 12.74V17a1 1 0 0 0 1 1h6a1 1 0 0 0 1-1v-2.26A7 7 0 0 0 12 2z",
  warning: "M1 21h22L12 2 1 21zm12-3h-2v-2h2v2zm0-4h-2v-4h2v4z",
  search:
    "M15.5 14h-.79l-.28-.27A6.47 6.47 0 0 0 16 9.5 6.5 6.5 0 1 0 9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z",
  send: "M2.01 21 23 12 2.01 3 2 10l15 2-15 2z",
  star: "M12 17.27 18.18 21l-1.64-7.03L22 9.24l-7.19-.61L12 2 9.19 8.63 2 9.24l5.46 4.73L5.82 21z",
  arrow_forward: "M12 4l-1.41 1.41L16.17 11H4v2h12.17l-5.58 5.59L12 20l8-8z",
  arrow_back: "M20 11H7.83l5.59-5.59L12 4l-8 8 8 8 1.41-1.41L7.83 13H20v-2z",
  close:
    "M19 6.41 17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z",
  school: "M5 13.18v4L12 21l7-3.82v-4L12 17l-7-3.82zM12 3 1 9l11 6 9-4.91V17h2V9L12 3z",
  dashboard_customize:
    "M3 3h8v8H3V3zm2 2v4h4V5H5zm8-2h8v8h-8V3zm2 2v4h4V5h-4zM3 13h8v8H3v-8zm2 2v4h4v-4H5zm11-2h2v3h3v2h-3v3h-2v-3h-3v-2h3v-3z",
  install_mobile:
    "M7 1h10a2 2 0 0 1 2 2v18a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V3a2 2 0 0 1 2-2zm0 3v16h10V4H7zm4 3h2v5h2.5L12 16l-3.5-4H11V7z",
  power:
    "M16.01 7 16 3h-2v4h-4V3H8v4h-.01C7 6.99 6 7.99 6 8.99v5.49L9.5 18v3h5v-3l3.5-3.51v-5.5c0-1-1-2-1.99-1.99z",
};

export function Icon({ name, size = 20 }: { name: string; size?: number }) {
  const line = LINES[name];
  if (line)
    return (
      <svg
        className="ag-icon"
        viewBox="0 0 24 24"
        width={size}
        height={size}
        fill="none"
        stroke="currentColor"
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        focusable="false"
      >
        <path d={line} />
      </svg>
    );
  const path = PATHS[name];
  if (!path) return null;
  return (
    <svg
      className="ag-icon"
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="currentColor"
      aria-hidden="true"
      focusable="false"
    >
      <path d={path} />
    </svg>
  );
}
