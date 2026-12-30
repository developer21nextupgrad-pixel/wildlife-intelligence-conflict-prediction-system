import React, { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  Camera,
  Clock,
  Eye,
  FileArchive,
  Laptop,
  MapPin,
  RefreshCw,
  Settings,
  ShieldAlert,
  Video,
} from 'lucide-react';
import { apiBridge } from '../../services/apiBridge';
import {
  OfficeSecurityDashboard,
  OfficeSecurityModuleStatus,
  OfficeSecuritySubTab,
} from '../../types/officeSecurity';
import { AuthenticatedUserProfile } from '../../utils/authStorage';
import {
  canAccessOfficeSecuritySubTab,
  formatOfficeModeLabel,
} from '../../utils/officeSecurityHelpers';
import { OfficeCamerasTab } from './OfficeCamerasTab';
import { OfficeEventsTab } from './OfficeEventsTab';
import { OfficeEvidenceTab } from './OfficeEvidenceTab';
import { OfficeObjectMonitoringTab } from './OfficeObjectMonitoringTab';
import { OfficeScheduleTab } from './OfficeScheduleTab';
import { OfficeSecurityDashboardTab } from './OfficeSecurityDashboardTab';
import { OfficeSettingsTab } from './OfficeSettingsTab';
import { OfficeZonesTab } from './OfficeZonesTab';

interface OfficeSecurityViewProps {
  currentUser: AuthenticatedUserProfile;
}

const SUB_TABS: Array<{
  id: OfficeSecuritySubTab;
  label: string;
  icon: React.ElementType;
}> = [
  { id: 'overview', label: 'Security Overview', icon: Activity },
  { id: 'live-cameras', label: 'Live Cameras', icon: Video },
  { id: 'cameras', label: 'Camera Management', icon: Camera },
  { id: 'zones', label: 'Security Zones', icon: MapPin },
  { id: 'schedule', label: 'Office Schedule', icon: Clock },
  { id: 'object-monitoring', label: 'Object Monitoring', icon: Laptop },
  { id: 'events', label: 'Security Events', icon: Eye },
  { id: 'evidence', label: 'Evidence Center', icon: FileArchive },
  { id: 'settings', label: 'Security Settings', icon: Settings },
];

const MODE_BADGE_CLASSES: Record<string, string> = {
  red: 'bg-red-950/80 text-red-300 border-red-700/70',
  amber: 'bg-amber-950/80 text-amber-300 border-amber-700/70',
  emerald: 'bg-emerald-950/80 text-emerald-300 border-emerald-700/70',
  sky: 'bg-sky-950/80 text-sky-300 border-sky-700/70',
  slate: 'bg-slate-800 text-slate-300 border-slate-700',
};

export const OfficeSecurityView: React.FC<OfficeSecurityViewProps> = ({ currentUser }) => {
  const [subTab, setSubTab] = useState<OfficeSecuritySubTab>('overview');
  const [statusData, setStatusData] = useState<OfficeSecurityModuleStatus | null>(null);
  const [dashboard, setDashboard] = useState<OfficeSecurityDashboard | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const fetchOverviewData = useCallback(async () => {
    setIsLoading(true);
    setLoadError(null);
    try {
      const [statusRes, dashRes] = await Promise.all([
        apiBridge.getOfficeSecurityStatus(),
        apiBridge.getOfficeSecurityDashboard(),
      ]);
      setStatusData(statusRes);
      setDashboard(dashRes);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Unable to reach Office Security API.';
      setLoadError(msg);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchOverviewData();
  }, [fetchOverviewData]);

  const visibleTabs = SUB_TABS.filter((tab) => canAccessOfficeSecuritySubTab(currentUser, tab.id));
  const modeDisplay = formatOfficeModeLabel(dashboard?.mode || statusData?.mode);
  const capabilities = dashboard?.capabilities || statusData?.capabilities || {};

  return (
    <div className="space-y-6">
      {/* Module Header */}
      <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-5 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2.5 flex-wrap">
            <div className="w-9 h-9 rounded-xl bg-sky-600/20 border border-sky-500/40 text-sky-400 flex items-center justify-center shrink-0">
              <ShieldAlert className="w-5 h-5" />
            </div>
            <h1 className="text-xl font-bold text-white tracking-tight">Office Security</h1>
            <span
              className={`text-[11px] font-mono px-2.5 py-0.5 rounded-md border ${
                MODE_BADGE_CLASSES[modeDisplay.tone]
              }`}
            >
              {modeDisplay.label}
            </span>
          </div>
          <p className="text-xs text-slate-400 max-w-3xl">
            {statusData?.disclaimer ||
              'Dedicated CCTV intrusion detection, restricted zone monitoring, and evidence management inside WICPS. Isolated from Wildlife Detection and Night Watch.'}
          </p>
        </div>

        <button
          type="button"
          onClick={() => void fetchOverviewData()}
          disabled={isLoading}
          className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-medium text-slate-200 transition disabled:opacity-50 self-start lg:self-auto"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? 'animate-spin' : ''}`} />
          <span>Refresh</span>
        </button>
      </div>

      {/* Sub-navigation */}
      <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
        {visibleTabs.map((tab) => {
          const Icon = tab.icon;
          const active = subTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setSubTab(tab.id)}
              className={`inline-flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-medium whitespace-nowrap transition border ${
                active
                  ? 'bg-emerald-600/90 text-white border-emerald-500/50 shadow-sm'
                  : 'bg-slate-900 text-slate-300 border-slate-800/80 hover:bg-slate-800 hover:text-white'
              }`}
            >
              <Icon className="w-3.5 h-3.5 shrink-0" />
              <span>{tab.label}</span>
            </button>
          );
        })}
      </div>

      {/* Overview Error State */}
      {loadError && subTab === 'overview' && (
        <div className="bg-red-950/50 border border-red-800/70 rounded-2xl p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div>
            <div className="text-sm font-semibold text-red-200">
              Unable to load Office Security data
            </div>
            <div className="text-xs text-red-300/90 mt-0.5">{loadError}</div>
          </div>
          <button
            type="button"
            onClick={() => void fetchOverviewData()}
            className="px-3 py-1.5 rounded-lg bg-red-900/60 hover:bg-red-800/70 border border-red-700 text-xs font-medium text-red-100 transition self-start sm:self-auto"
          >
            Retry
          </button>
        </div>
      )}

      {/* Active Sub-Tab */}
      {subTab === 'overview' && (
        <OfficeSecurityDashboardTab
          dashboard={dashboard}
          capabilities={capabilities}
          onNavigateTab={(t) => setSubTab(t)}
        />
      )}
      {subTab === 'live-cameras' && (
        <OfficeCamerasTab
          mode="live"
          currentUser={currentUser}
          onChanged={() => void fetchOverviewData()}
        />
      )}
      {subTab === 'cameras' && (
        <OfficeCamerasTab
          mode="manage"
          currentUser={currentUser}
          onChanged={() => void fetchOverviewData()}
        />
      )}
      {subTab === 'zones' && (
        <OfficeZonesTab
          currentUser={currentUser}
          onChanged={() => void fetchOverviewData()}
        />
      )}
      {subTab === 'schedule' && (
        <OfficeScheduleTab
          currentUser={currentUser}
          onChanged={() => void fetchOverviewData()}
        />
      )}
      {subTab === 'object-monitoring' && (
        <OfficeObjectMonitoringTab
          currentUser={currentUser}
          onChanged={() => void fetchOverviewData()}
        />
      )}
      {subTab === 'events' && (
        <OfficeEventsTab
          currentUser={currentUser}
          onChanged={() => void fetchOverviewData()}
        />
      )}
      {subTab === 'evidence' && <OfficeEvidenceTab currentUser={currentUser} />}
      {subTab === 'settings' && <OfficeSettingsTab />}
    </div>
  );
};
