import { AuthenticatedUserProfile, hasMinimumRole } from './authStorage';
import {
  OfficeSecurityEventType,
  OfficeSecurityModeStatus,
  OfficeSecuritySeverity,
  OfficeSecuritySubTab,
  OfficeSecurityZoneType,
} from '../types/officeSecurity';

export function canManageOfficeSecurityConfig(user: AuthenticatedUserProfile | null): boolean {
  return hasMinimumRole(user, 'admin');
}

export function canReviewOfficeSecurityEvents(user: AuthenticatedUserProfile | null): boolean {
  return hasMinimumRole(user, 'reviewer');
}

export function canViewOfficeSecurity(user: AuthenticatedUserProfile | null): boolean {
  return hasMinimumRole(user, 'operator');
}

export function canAccessOfficeSecuritySubTab(
  user: AuthenticatedUserProfile | null,
  subTab: OfficeSecuritySubTab
): boolean {
  if (!canViewOfficeSecurity(user)) return false;
  if (subTab === 'settings') return canManageOfficeSecurityConfig(user);
  if (subTab === 'evidence') return canReviewOfficeSecurityEvents(user);
  return true;
}

export function formatOfficeSecurityEventType(eventType: OfficeSecurityEventType | string): string {
  switch (eventType) {
    case 'unauthorized_person_detected':
      return 'Unauthorized Person';
    case 'restricted_zone_entry':
      return 'Restricted Zone Entry';
    case 'loitering_detected':
      return 'Loitering Detected';
    case 'possible_laptop_removal':
      return 'Possible Laptop Removal';
    case 'camera_disconnected':
      return 'Camera Disconnected';
    case 'camera_restored':
      return 'Camera Restored';
    case 'suspicious_activity':
      return 'Suspicious Activity';
    default:
      return String(eventType).replace(/_/g, ' ');
  }
}

export function formatOfficeModeLabel(mode?: OfficeSecurityModeStatus | null): {
  label: string;
  tone: 'emerald' | 'amber' | 'sky' | 'red' | 'slate';
} {
  if (!mode) return { label: 'Unknown', tone: 'slate' };
  switch (mode.effectiveMode) {
    case 'armed_restricted':
      return { label: 'Armed (Restricted Hours)', tone: 'red' };
    case 'after_hours_closed':
      return { label: 'Armed (After Hours)', tone: 'amber' };
    case 'open_business_hours':
      return { label: 'Open Business Hours', tone: 'emerald' };
    case 'maintenance':
      return { label: 'Maintenance Mode', tone: 'sky' };
    case 'disarmed':
      return { label: 'Disarmed', tone: 'slate' };
    default:
      return { label: mode.effectiveMode, tone: 'slate' };
  }
}

export function formatZoneTypeLabel(zoneType: OfficeSecurityZoneType | string): string {
  switch (zoneType) {
    case 'entrance':
      return 'Entrance';
    case 'workstation':
      return 'Workstation';
    case 'server_room':
      return 'Server Room';
    case 'storage':
      return 'Storage';
    case 'exit':
      return 'Exit';
    case 'restricted':
      return 'Restricted Area';
    default:
      return 'Other';
  }
}

export function getSeverityBadgeClass(severity: OfficeSecuritySeverity | string): string {
  switch (severity) {
    case 'Critical':
      return 'bg-red-950/90 text-red-300 border-red-700/80';
    case 'High':
      return 'bg-orange-950/80 text-orange-300 border-orange-700/70';
    case 'Medium':
      return 'bg-amber-950/80 text-amber-300 border-amber-700/70';
    default:
      return 'bg-slate-800 text-slate-300 border-slate-700';
  }
}

export function getEventStatusBadgeClass(status: string): string {
  switch (status) {
    case 'open':
      return 'bg-red-950/70 text-red-300 border-red-800/70';
    case 'acknowledged':
      return 'bg-amber-950/70 text-amber-300 border-amber-800/70';
    case 'resolved':
      return 'bg-emerald-950/70 text-emerald-300 border-emerald-800/70';
    case 'false_positive':
      return 'bg-slate-800 text-slate-300 border-slate-700';
    default:
      return 'bg-slate-800 text-slate-400 border-slate-700';
  }
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function normalizeOfficeSecurityTabId(tab: string): string | null {
  const norm = (tab || '').trim().toLowerCase();
  if (norm === 'office-security' || norm === 'office_security' || norm === 'officesecurity') {
    return 'office-security';
  }
  return null;
}

export function isValidHhmmTime(value: string): boolean {
  const trimmed = (value || '').trim();
  const match = /^(\d{2}):(\d{2})$/.exec(trimmed);
  if (!match) return false;
  const hh = Number(match[1]);
  const mm = Number(match[2]);
  return hh >= 0 && hh <= 23 && mm >= 0 && mm <= 59;
}

export function validateOfficeCameraForm(input: {
  cameraCode: string;
  name: string;
  officeLocation: string;
  streamUrl?: string;
  isCreate: boolean;
}): string | null {
  if (input.cameraCode.trim().length < 2) return 'Camera code must be at least 2 characters.';
  if (input.name.trim().length < 2) return 'Camera name must be at least 2 characters.';
  if (input.officeLocation.trim().length < 2) return 'Office location is required.';
  if (input.isCreate) {
    const url = (input.streamUrl || '').trim().toLowerCase();
    if (!url.startsWith('rtsp://') && !url.startsWith('rtsps://')) {
      return 'Stream URL must start with rtsp:// or rtsps://.';
    }
  } else if (input.streamUrl && input.streamUrl.trim()) {
    const url = input.streamUrl.trim().toLowerCase();
    if (!url.startsWith('rtsp://') && !url.startsWith('rtsps://')) {
      return 'Updated stream URL must start with rtsp:// or rtsps://.';
    }
  }
  return null;
}

export function validateOfficeScheduleForm(input: {
  name: string;
  openingTime: string;
  closingTime: string;
  restrictedStartTime: string;
  restrictedEndTime: string;
  timezoneName: string;
  workingDays: number[];
}): string | null {
  if (input.name.trim().length < 2) return 'Schedule name must be at least 2 characters.';
  if (!isValidHhmmTime(input.openingTime)) return 'Opening time must use HH:MM (24-hour) format.';
  if (!isValidHhmmTime(input.closingTime)) return 'Closing time must use HH:MM (24-hour) format.';
  if (!isValidHhmmTime(input.restrictedStartTime)) {
    return 'Restricted start time must use HH:MM (24-hour) format.';
  }
  if (!isValidHhmmTime(input.restrictedEndTime)) {
    return 'Restricted end time must use HH:MM (24-hour) format.';
  }
  if (!input.timezoneName.trim()) return 'Timezone is required (e.g., Asia/Kolkata).';
  if (!input.workingDays.length) return 'Select at least one working day.';
  return null;
}

export function clampNormalizedPoint(x: number, y: number): [number, number] {
  const cx = Math.max(0, Math.min(1, Number.isFinite(x) ? x : 0));
  const cy = Math.max(0, Math.min(1, Number.isFinite(y) ? y : 0));
  return [Math.round(cx * 10000) / 10000, Math.round(cy * 10000) / 10000];
}

export function rectanglePointsToPolygon(
  a: [number, number],
  b: [number, number]
): Array<[number, number]> {
  const x0 = Math.min(a[0], b[0]);
  const x1 = Math.max(a[0], b[0]);
  const y0 = Math.min(a[1], b[1]);
  const y1 = Math.max(a[1], b[1]);
  return [
    clampNormalizedPoint(x0, y0),
    clampNormalizedPoint(x1, y0),
    clampNormalizedPoint(x1, y1),
    clampNormalizedPoint(x0, y1),
  ];
}

export function validateZonePolygon(points: Array<[number, number]>): string | null {
  if (!Array.isArray(points) || points.length < 3) {
    return 'A zone requires at least 3 polygon vertices (or drag a rectangle).';
  }
  for (const [x, y] of points) {
    if (!Number.isFinite(x) || !Number.isFinite(y) || x < 0 || x > 1 || y < 0 || y > 1) {
      return 'Zone coordinates must remain inside the camera frame.';
    }
  }
  let area2 = 0;
  for (let i = 0; i < points.length; i += 1) {
    const [x1, y1] = points[i];
    const [x2, y2] = points[(i + 1) % points.length];
    area2 += x1 * y2 - x2 * y1;
  }
  if (Math.abs(area2) * 0.5 < 0.001) {
    return 'Zone area is too small. Draw a larger region on the camera frame.';
  }
  return null;
}

export const WEEKDAY_OPTIONS: Array<{ day: number; label: string; short: string }> = [
  { day: 0, label: 'Monday', short: 'Mon' },
  { day: 1, label: 'Tuesday', short: 'Tue' },
  { day: 2, label: 'Wednesday', short: 'Wed' },
  { day: 3, label: 'Thursday', short: 'Thu' },
  { day: 4, label: 'Friday', short: 'Fri' },
  { day: 5, label: 'Saturday', short: 'Sat' },
  { day: 6, label: 'Sunday', short: 'Sun' },
];
