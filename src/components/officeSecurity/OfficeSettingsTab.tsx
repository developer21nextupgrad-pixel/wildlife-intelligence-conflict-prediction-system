import React, { useCallback, useEffect, useState } from 'react';
import { Bell, Check, RefreshCw, RotateCcw } from 'lucide-react';
import { apiBridge } from '../../services/apiBridge';
import {
  OfficeNotificationChannelStatus,
  OfficeSecurityAlertChannel,
} from '../../types/officeSecurity';

export const OfficeSettingsTab: React.FC = () => {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [sweeping, setSweeping] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [retentionDays, setRetentionDays] = useState('30');
  const [enabledChannels, setEnabledChannels] = useState<OfficeSecurityAlertChannel[]>(['in_app']);
  const [emailInput, setEmailInput] = useState('');
  const [emailRecipients, setEmailRecipients] = useState<string[]>([]);
  const [personConf, setPersonConf] = useState('0.45');
  const [loiterSec, setLoiterSec] = useState('60');
  const [cooldownSec, setCooldownSec] = useState('90');
  const [detectorBackend, setDetectorBackend] = useState('baseline_diff_heuristic');
  const [channelStatus, setChannelStatus] = useState<
    Record<string, OfficeNotificationChannelStatus>
  >({});

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [settings, chStatus] = await Promise.all([
        apiBridge.getOfficeSecuritySettings(),
        apiBridge.getOfficeSecurityNotificationStatus(),
      ]);
      setRetentionDays(String(settings.retentionDays));
      setEnabledChannels(settings.enabledChannels);
      setEmailRecipients(settings.emailRecipients);
      setPersonConf(String(settings.defaultPersonConfidence));
      setLoiterSec(String(settings.defaultLoiteringSeconds));
      setCooldownSec(String(settings.defaultCooldownSeconds));
      setDetectorBackend(settings.objectDetectorBackend);
      setChannelStatus(chStatus);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load Office Security settings.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const toggleChannel = (ch: OfficeSecurityAlertChannel) => {
    setEnabledChannels((prev) =>
      prev.includes(ch) ? prev.filter((x) => x !== ch) : [...prev, ch]
    );
  };

  const addEmail = () => {
    const clean = emailInput.trim().toLowerCase();
    if (!clean) return;
    if (!clean.includes('@') || clean.includes(' ')) {
      setError('Enter a valid email address.');
      return;
    }
    if (!emailRecipients.includes(clean)) {
      setEmailRecipients((prev) => [...prev, clean]);
    }
    setEmailInput('');
    setError(null);
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      await apiBridge.updateOfficeSecuritySettings({
        retentionDays: Math.max(1, Math.min(365, Number(retentionDays) || 30)),
        enabledChannels: enabledChannels.length ? enabledChannels : ['in_app'],
        emailRecipients,
        defaultPersonConfidence: Math.max(0.05, Math.min(0.99, Number(personConf) || 0.45)),
        defaultLoiteringSeconds: Math.max(5, Math.min(3600, Number(loiterSec) || 60)),
        defaultCooldownSeconds: Math.max(5, Math.min(3600, Number(cooldownSec) || 90)),
      });
      setNotice('Office Security settings saved.');
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to save settings.');
    } finally {
      setSaving(false);
    }
  };

  const handleProcessRetries = async () => {
    setSweeping(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiBridge.processOfficeSecurityAlertRetries();
      setNotice(
        `Retry sweep finished: ${res.processed} processed (${res.sent} sent, ${res.failed} failed, ${res.skipped} skipped).`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Alert retry sweep failed.');
    } finally {
      setSweeping(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-white">Office Security Settings</h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Admin-only retention policy, notification channels, email recipients, and detection
            defaults.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={sweeping}
            onClick={() => void handleProcessRetries()}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-sky-900/60 hover:bg-sky-800 border border-sky-700 text-xs font-medium text-sky-100 disabled:opacity-50"
          >
            <RotateCcw className={`w-3.5 h-3.5 ${sweeping ? 'animate-spin' : ''}`} />
            Process Alert Retries
          </button>
          <button
            type="button"
            onClick={() => void loadData()}
            className="p-2 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="bg-red-950/60 border border-red-800 rounded-xl p-3 text-xs text-red-200">
          {error}
        </div>
      )}
      {notice && (
        <div className="bg-emerald-950/60 border border-emerald-800 rounded-xl p-3 text-xs text-emerald-200">
          {notice}
        </div>
      )}

      {/* Channel Health Status */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {(['in_app', 'email', 'whatsapp'] as OfficeSecurityAlertChannel[]).map((ch) => {
          const st = channelStatus[ch];
          return (
            <div
              key={ch}
              className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4 space-y-1.5 text-xs"
            >
              <div className="flex items-center justify-between">
                <span className="font-semibold text-white uppercase font-mono flex items-center gap-1.5">
                  <Bell className="w-3.5 h-3.5 text-sky-400" />
                  {ch.replace('_', ' ')}
                </span>
                <span
                  className={`text-[10px] font-mono px-2 py-0.5 rounded border ${
                    st?.configured
                      ? 'bg-emerald-950/70 text-emerald-300 border-emerald-800'
                      : 'bg-amber-950/70 text-amber-300 border-amber-800'
                  }`}
                >
                  {st?.status?.replace(/_/g, ' ') || 'unknown'}
                </span>
              </div>
              <p className="text-[11px] text-slate-400">{st?.detail || 'Status loading...'}</p>
            </div>
          );
        })}
      </div>

      <form
        onSubmit={handleSave}
        className="bg-slate-900 border border-slate-800/80 rounded-2xl p-5 space-y-5 text-xs"
      >
        <div className="space-y-2">
          <span className="text-slate-300 font-semibold block">Enabled Alert Channels</span>
          <div className="flex flex-wrap gap-3">
            {(['in_app', 'email', 'whatsapp'] as OfficeSecurityAlertChannel[]).map((ch) => (
              <label
                key={ch}
                className="inline-flex items-center gap-2 px-3 py-2 rounded-xl bg-slate-950 border border-slate-800 cursor-pointer"
              >
                <input
                  type="checkbox"
                  checked={enabledChannels.includes(ch)}
                  onChange={() => toggleChannel(ch)}
                />
                <span className="uppercase font-mono text-slate-200">{ch.replace('_', ' ')}</span>
              </label>
            ))}
          </div>
        </div>

        <div className="space-y-2">
          <span className="text-slate-300 font-semibold block">Email Alert Recipients</span>
          <div className="flex gap-2">
            <input
              type="email"
              value={emailInput}
              onChange={(e) => setEmailInput(e.target.value)}
              placeholder="security-team@example.com"
              className="flex-1 max-w-sm rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
            />
            <button
              type="button"
              onClick={addEmail}
              className="px-3.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-100"
            >
              Add Recipient
            </button>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {emailRecipients.map((em) => (
              <span
                key={em}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-800 font-mono text-[11px] text-slate-200"
              >
                {em}
                <button
                  type="button"
                  onClick={() => setEmailRecipients((prev) => prev.filter((x) => x !== em))}
                  className="text-slate-500 hover:text-red-300"
                >
                  ×
                </button>
              </span>
            ))}
            {emailRecipients.length === 0 && (
              <span className="text-[11px] text-slate-500">
                No email recipients configured yet.
              </span>
            )}
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          <label className="space-y-1">
            <span className="text-slate-400">Evidence Retention (days)</span>
            <input
              type="number"
              min="1"
              max="365"
              value={retentionDays}
              onChange={(e) => setRetentionDays(e.target.value)}
              className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono"
            />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Default Person Confidence</span>
            <input
              type="number"
              step="0.05"
              min="0.05"
              max="0.99"
              value={personConf}
              onChange={(e) => setPersonConf(e.target.value)}
              className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono"
            />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Default Loitering (s)</span>
            <input
              type="number"
              min="5"
              max="3600"
              value={loiterSec}
              onChange={(e) => setLoiterSec(e.target.value)}
              className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono"
            />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Default Cooldown (s)</span>
            <input
              type="number"
              min="5"
              max="3600"
              value={cooldownSec}
              onChange={(e) => setCooldownSec(e.target.value)}
              className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono"
            />
          </label>
        </div>

        <div className="text-[11px] font-mono text-slate-500">
          Default Object Detector Backend: <span className="text-slate-300">{detectorBackend}</span>
        </div>

        <button
          type="submit"
          disabled={saving}
          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold disabled:opacity-50"
        >
          <Check className="w-3.5 h-3.5" />
          {saving ? 'Saving...' : 'Save Settings'}
        </button>
      </form>
    </div>
  );
};
