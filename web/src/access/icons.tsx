const PATHS = {
  building: "M4 21V4h10v17 M14 9h6v12 M2 21h20 M7 8h4 M7 12h4 M7 16h4",
  copy: "M9 9h11v11H9z M5 15H4V4h11v1",
  lock: "M6 11h12v10H6z M8 11V8a4 4 0 0 1 8 0v3",
  warn: "M12 4L2.5 20h19z M12 10v5 M12 17.5v.5",
  key: "M7.500 12.500a4 4 0 1 0 0 8 4 4 0 0 0 0-8z M10.500 13.500L20 4 M16.500 7.500l2.500 2.500 M14 10l2 2",
  devices: "M3 5h13v10H3z M19 9h2v11h-6v-2",
  out: "M10 4H4v16h6 M14 8l4 4-4 4 M8 12h10",
  link: "M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1 M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1",
  plus: "M12 5v14 M5 12h14",
  check: "M5 12.500l4.500 4.500L19 7",
  chev: "M9 6l6 6-6 6",
  down: "M6 9l6 6 6-6",
  clock: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M12 7v5l3 3",
  term: "M5 7l5 5-5 5 M13 17h6",
  people: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z M3 20c0-3.3 2.7-6 6-6s6 2.700 6 6 M16 5a3 3 0 0 1 0 6 M18 14.500c1.8.9 3 2.900 3 5.500",
};
export type IconName = keyof typeof PATHS;
export const Icon = ({ name, className }: { name: IconName; className?: string }) => (
  <svg className={"acIcon" + (className ? " " + className : "")} viewBox="0 0 24 24" aria-hidden="true">
    <path d={PATHS[name]} />
  </svg>
);
