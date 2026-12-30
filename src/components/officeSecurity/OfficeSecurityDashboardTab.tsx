import React from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { AlertTriangle, Camera, Clock, ShieldCheck } from 'lucide-react';
import {
  OfficeSecurityCapability,
  OfficeSecurityDashboard,
} from '../../types/officeSecurity';
import {
  formatOfficeSecurityEventType,
  getEventStatusBadgeClass,
  getSeverityBadgeClass,
} from '../../utils/officeSecurityHelpers';

interface OfficeSecurityDashboardTabProps {
  dashboard: OfficeSecurityDashboard | null;
  capabilities: Record<string, OfficeSecurityCapability>;
  onNavigateTab: (tab: 'live-cameras' | 'cameras' | 'zones' | 'schedule' | 'events') => void;
}

const ALERT_STATUS_COLORS: Record<string, string> = {
  delivered: '#10b981',
  sent: '#38bdf8',
  pending: '#f59e0b',
  failed: '#ef4444',
  skipped: '#64748b',
};

export const OfficeSecurityDashboardTab: React.FC<OfficeSecurityDashboardTabProps> = ({
  dashboard,
  capabilities,
  onNavigateTab,
}) => {
  const schedule = dashboard?.scheduleSummary;
  const alertChartData = Object.entries(dashboard?.alertDeliverySummary || {}).map(
    ([name, count]) => ({
      name: name.charAt(0).toUpperCase() + name.slice(1),
      key: name,
      count: Number(count || 0),
    })
  );

  const cameraChartData = (dashboard?.cameraActivity || []).map((c) => ({
    name: c.cameraCode || c.name,
    fullName: c.name,
    events: c.eventCount,
  }));

  return (
    <div className="space-y-6">
      {/* KPI Cards (real DB metrics only) */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4">
          <div className="flex items-center justify-between">
            <span className="text-[11px] uppercase font-mono tracking-wider text-slate-400">
              Office Cameras
            </span>
            <Camera className="w-4 h-4 text-sky-400" />
          </div>
          <div className="text-2xl font-bold text-white mt-2">
            {dashboard ? dashboard.totalCameras : '—'}
          </div>
          <div className="text-xs text-slate-400 mt-1 font-mono">
            {dashboard
              ? `${dashboard.onlineCameras} online · ${dashboard.activeWorkers} workers · ${dashboard.offlineCameras} offline`
              : 'Loading counts...'}
          </div>
        </div>

        <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4">
          <div className="flex items-center justify-between">
            <span className="text-[11px] uppercase font-mono tracking-wider text-slate-400">
              Active Incidents
            </span>
            <AlertTriangle className="w-4 h-4 text-amber-400" />
          </div>
          <div className="text-2xl font-bold text-white mt-2">
            {dashboard ? dashboard.activeIncidents : '—'}
          </div>
          <div className="text-xs text-slate-400 mt-1 font-mono">
            {dashboard
              ? `${dashboard.highRiskEvents} high / critical open`
              : 'Loading counts...'}
          </div>
        </div>

        <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4">
          <div className="flex items-center justify-between">
            <span className="text-[11px] uppercase font-mono tracking-wider text-slate-400">
              Today&apos;s Events
            </span>
            <ShieldCheck className="w-4 h-4 text-emerald-400" />
          </div>
          <div className="text-2xl font-bold text-white mt-2">
            {dashboard ? dashboard.todayEvents : '—'}
          </div>
          <div className="text-xs text-slate-400 mt-1 font-mono">
            {dashboard
              ? `Sent: ${dashboard.alertDeliverySummary.sent ?? 0} · Delivered: ${
                  dashboard.alertDeliverySummary.delivered ?? 0
                } · Failed: ${dashboard.alertDeliverySummary.failed ?? 0}`
              : 'Loading counts...'}
          </div>
        </div>

        <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4">
          <div className="flex items-center justify-between">
            <span className="text-[11px] uppercase font-mono tracking-wider text-slate-400">
              Office Schedule
            </span>
            <Clock className="w-4 h-4 text-sky-400" />
          </div>
          <div className="text-sm font-semibold text-white mt-2 font-mono">
            {schedule ? `${schedule.openingTime}–${schedule.closingTime} open` : '—'}
          </div>
          <div className="text-xs text-slate-400 mt-1 font-mono">
            {schedule
              ? `Restricted: ${schedule.restrictedStartTime}–${schedule.restrictedEndTime} (${schedule.timezoneName})`
              : 'Loading schedule...'}
          </div>
          {schedule && !schedule.configured && (
            <button
              type="button"
              onClick={() => onNavigateTab('schedule')}
              className="text-[11px] text-amber-300 hover:text-amber-200 underline mt-1"
            >
              Using default policy — configure schedule
            </button>
          )}
        </div>
      </div>

      {/* Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-5">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-sm font-semibold text-white">Camera-wise Event Activity</h2>
            <button
              type="button"
              onClick={() => onNavigateTab('cameras')}
              className="text-[11px] font-mono text-sky-400 hover:text-sky-300"
            >
              Manage cameras
            </button>
          </div>
          {cameraChartData.length === 0 ? (
            <div className="h-52 flex items-center justify-center text-xs text-slate-400 border border-dashed border-slate-800 rounded-xl px-4 text-center">
              No Office Security cameras configured yet. Add an RTSP camera or link an existing
              Night Watch CCTV camera to track activity.
            </div>
          ) : (
            <div className="h-52">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={cameraChartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="name" tick={{ fill: '#94a3b8', fontSize: 11 }} />
                  <YAxis allowDecimals={false} tick={{ fill: '#94a3b8', fontSize: 11 }} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: '#0f172a',
                      borderColor: '#334155',
                      borderRadius: '0.75rem',
                      fontSize: '12px',
                      color: '#e2e8f0',
                    }}
                  />
                  <Bar dataKey="events" fill="#38bdf8" radius={[6, 6, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-5">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-sm font-semibold text-white">Alert Delivery Summary</h2>
            <span className="text-[11px] font-mono text-slate-400">All channels</span>
          </div>
          {alertChartData.every((d) => d.count === 0) ? (
            <div className="h-52 flex items-center justify-center text-xs text-slate-400 border border-dashed border-slate-800 rounded-xl px-4 text-center">
              No alert deliveries recorded yet. Delivery counts will populate when security events
              trigger notifications.
            </div>
          ) : (
            <div className="h-52">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={alertChartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="name" tick={{ fill: '#94a3b8', fontSize: 11 }} />
                  <YAxis allowDecimals={false} tick={{ fill: '#94a3b8', fontSize: 11 }} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: '#0f172a',
                      borderColor: '#334155',
                      borderRadius: '0.75rem',
                      fontSize: '12px',
                      color: '#e2e8f0',
                    }}
                  />
                  <Bar dataKey="count" radius={[6, 6, 0, 0]}>
                    {alertChartData.map((entry) => (
                      <Cell
                        key={entry.key}
                        fill={ALERT_STATUS_COLORS[entry.key] || '#64748b'}
                      />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      </div>

      {/* Recent Timeline + Capabilities */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-5">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-sm font-semibold text-white">Recent Security Timeline</h2>
            <button
              type="button"
              onClick={() => onNavigateTab('events')}
              className="text-[11px] font-mono text-sky-400 hover:text-sky-300"
            >
              View all events
            </button>
          </div>
          {!dashboard || dashboard.recentEvents.length === 0 ? (
            <div className="text-xs text-slate-400 py-8 text-center border border-dashed border-slate-800 rounded-xl">
              No Office Security events recorded yet.
            </div>
          ) : (
            <div className="space-y-2.5">
              {dashboard.recentEvents.map((ev) => (
                <div
                  key={ev.id}
                  className="p-3 rounded-xl bg-slate-950/70 border border-slate-800 flex items-start justify-between gap-3"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-xs font-semibold text-slate-100">
                        {formatOfficeSecurityEventType(ev.eventType)}
                      </span>
                      <span
                        className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${getEventStatusBadgeClass(
                          ev.status
                        )}`}
                      >
                        {ev.status.replace(/_/g, ' ')}
                      </span>
                    </div>
                    <div className="text-[11px] text-slate-400 truncate mt-0.5">{ev.summary}</div>
                    <div className="text-[10px] font-mono text-slate-500 mt-1">
                      {new Date(ev.eventTimestamp).toLocaleString()}
                    </div>
                  </div>
                  <span
                    className={`text-[10px] font-mono px-2 py-0.5 rounded border shrink-0 ${getSeverityBadgeClass(
                      ev.severity
                    )}`}
                  >
                    {ev.severity}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-5">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-sm font-semibold text-white">Runtime Capability Matrix</h2>
            <span className="text-[11px] font-mono text-slate-400">Backend-reported</span>
          </div>
          {Object.keys(capabilities).length === 0 ? (
            <div className="text-xs text-slate-400 py-8 text-center border border-dashed border-slate-800 rounded-xl">
              Connect the backend API to inspect active Office Security capabilities.
            </div>
          ) : (
            <div className="space-y-2.5">
              {Object.entries(capabilities).map(([key, cap]) => (
                <div
                  key={key}
                  className="p-3 rounded-xl bg-slate-950/70 border border-slate-800 space-y-1"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-slate-100 capitalize">
                      {key.replace(/_/g, ' ')}
                    </span>
                    <span
                      className={`text-[10px] font-mono px-2 py-0.5 rounded border ${
                        cap.availableInCodebase
                          ? 'bg-emerald-950/70 text-emerald-300 border-emerald-800/70'
                          : 'bg-amber-950/70 text-amber-300 border-amber-800/70'
                      }`}
                    >
                      {cap.status.replace(/_/g, ' ')}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-300">{cap.model}</div>
                  {cap.notes && <div className="text-[11px] text-slate-500">{cap.notes}</div>}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
