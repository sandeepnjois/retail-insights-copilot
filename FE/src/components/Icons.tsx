// Small stroke icons (24px grid, currentColor) used across the UI.
type P = { size?: number; className?: string }

const svg = (size: number, className: string | undefined, children: React.ReactNode) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}
       strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">{children}</svg>
)

export const BackIcon = ({ size = 18, className }: P) => svg(size, className, <path d="M15 18l-6-6 6-6" />)
export const PinIcon = ({ size = 13, className }: P) =>
  svg(size, className, <><path d="M9 4h6l-1 5 3 3v2H7v-2l3-3-1-5z" /><path d="M12 14v6" /></>)
export const InfoIcon = ({ size = 15, className }: P) =>
  svg(size, className, <><circle cx="12" cy="12" r="9" /><path d="M12 11v5" /><path d="M12 7.5h.01" /></>)
export const DownloadIcon = ({ size = 15, className }: P) =>
  svg(size, className, <><path d="M12 4v11" /><path d="M7 10l5 5 5-5" /><path d="M5 20h14" /></>)
export const CopyIcon = ({ size = 15, className }: P) =>
  svg(size, className, <><rect x="9" y="9" width="11" height="11" rx="2" /><path d="M5 15V6a2 2 0 0 1 2-2h9" /></>)
export const CheckIcon = ({ size = 15, className }: P) => svg(size, className, <path d="M5 12.5l4.5 4.5L19 7.5" />)
export const ThumbUpIcon = ({ size = 15, className }: P) =>
  svg(size, className, <><path d="M7 11v9H4v-9h3z" /><path d="M7 11l4-7a2 2 0 0 1 3 1.7V10h5a2 2 0 0 1 2 2.3l-1.2 6A2 2 0 0 1 17.8 20H7" /></>)
export const ThumbDownIcon = ({ size = 15, className }: P) =>
  svg(size, className, <><path d="M7 13V4H4v9h3z" /><path d="M7 13l4 7a2 2 0 0 0 3-1.7V14h5a2 2 0 0 0 2-2.3l-1.2-6A2 2 0 0 0 17.8 4H7" /></>)
export const TableIcon = ({ size = 15, className }: P) =>
  svg(size, className, <><rect x="3.5" y="5" width="17" height="14" rx="2" /><path d="M3.5 10h17M9.5 10v9" /></>)
export const HelpIcon = ({ size = 17, className }: P) =>
  svg(size, className, <><circle cx="12" cy="12" r="9" /><path d="M9.6 9.3a2.5 2.5 0 0 1 4.8.9c0 1.7-2.4 2.2-2.4 3.6" /><path d="M12 17h.01" /></>)
export const SidebarIcon = ({ size = 17, className }: P) =>
  svg(size, className, <><rect x="3.5" y="4.5" width="17" height="15" rx="2.5" /><path d="M9.5 4.5v15" /></>)
export const ExpandIcon = ({ size = 15, className }: P) =>
  svg(size, className, <><path d="M4 9V4h5" /><path d="M20 9V4h-5" /><path d="M4 15v5h5" /><path d="M20 15v5h-5" /></>)
export const PlusIcon =({ size = 17, className }: P) => svg(size, className, <path d="M12 5v14M5 12h14" />)
export const CloseIcon = ({ size = 17, className }: P) => svg(size, className, <path d="M6 6l12 12M18 6L6 18" />)
export const ChartIcon = ({ size = 15, className }: P) =>
  svg(size, className, <><path d="M4 20h16" /><path d="M7 16v-5M12 16V7M17 16v-8" /></>)
export const MicIcon = ({ size = 17, className }: P) =>
  svg(size, className, <><rect x="9" y="3.5" width="6" height="11" rx="3" /><path d="M5.5 11a6.5 6.5 0 0 0 13 0" /><path d="M12 17.5V21" /></>)
export const SpeakerIcon = ({ size = 15, className }: P) =>
  svg(size, className, <><path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z" /><path d="M15.5 9a4 4 0 0 1 0 6" /><path d="M18 6.5a7.5 7.5 0 0 1 0 11" /></>)
export const StopIcon = ({ size = 15, className }: P) =>
  svg(size, className, <rect x="6.5" y="6.5" width="11" height="11" rx="2" fill="currentColor" stroke="none" />)
export const PaperclipIcon = ({ size = 17, className }: P) =>
  svg(size, className, <path d="M20 11.5l-8.2 8.2a5 5 0 0 1-7.1-7.1l8.6-8.6a3.4 3.4 0 0 1 4.8 4.8l-8.6 8.6a1.7 1.7 0 0 1-2.4-2.4L15 7.1" />)
export const FilesIcon = ({ size = 17, className }: P) =>
  svg(size, className, <><path d="M4 7.5V18a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9.5a2 2 0 0 0-2-2h-6.2L9.9 5.3A1.5 1.5 0 0 0 8.7 4.8H6A2 2 0 0 0 4 6.8z" /><path d="M8 13h8M8 16.5h5" /></>)
export const TrashIcon = ({ size = 15, className }: P) =>
  svg(size, className, <><path d="M4.5 7h15" /><path d="M9.5 7V5h5v2" /><path d="M6.5 7l1 12.5h9l1-12.5" /></>)
export const WaveIcon = ({ size = 17, className }: P) =>
  svg(size, className, <path d="M4 10v4M8 7v10M12 4v16M16 7v10M20 10v4" />)
export const MicOffIcon = ({ size = 17, className }: P) =>
  svg(size, className, <><path d="M9 9v2.5a3 3 0 0 0 5.1 2.1M15 10.5V6.5a3 3 0 0 0-5.7-1.3" /><path d="M5.5 11a6.5 6.5 0 0 0 10.8 4.9M18.3 13a6.5 6.5 0 0 0 .2-2" /><path d="M12 17.5V21" /><path d="M4 4l16 16" /></>)
export const PhoneOffIcon = ({ size = 17, className }: P) =>
  svg(size, className, <><path d="M3.5 14.5c4.7-4.2 12.3-4.2 17 0l-1.8 2.4a1 1 0 0 1-1.3.3l-2.6-1.4a1 1 0 0 1-.5-1v-1.6a11 11 0 0 0-4.6 0v1.6a1 1 0 0 1-.5 1l-2.6 1.4a1 1 0 0 1-1.3-.3z" /></>)
export const SettingsIcon = ({ size = 17, className }: P) =>
  svg(size, className, <><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" /></>)
export const QueueIcon = ({ size = 17, className }: P) =>
  svg(size, className, <><path d="M4 6h11M4 11h11M4 16h7" /><path d="M18 13v6M15 16h6" /></>)
export const SteerIcon = ({ size = 14, className }: P) =>
  svg(size, className, <><path d="M4 17c4 0 5-3 7-6s3-6 9-6" /><path d="M16 3l4 2-2 4" /></>)
export const DocIcon = ({ size = 14, className }: P) =>
  svg(size, className, <><path d="M7 3.5h7l4 4V19a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 6 19V5a1.5 1.5 0 0 1 1-1.5z" /><path d="M14 3.5V8h4M9 12h6M9 15.5h6" /></>)
export const BellIcon = ({ size = 17, className }: P) =>
  svg(size, className, <><path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 2h-15z" /><path d="M10 20.5a2.2 2.2 0 0 0 4 0" /></>)
