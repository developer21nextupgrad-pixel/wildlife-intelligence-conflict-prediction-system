import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Calendar, Check, Clock, Play, Plus, Shield, Trash2 } from 'lucide-react';
import { apiBridge } from '../../services/apiBridge';
import {
  OfficeSecurityModeStatus,
  OfficeSecurityOverrideMode,
  OfficeSecuritySchedule,
  OfficeSecurityTempException,
} from '../../types/officeSecurity';
import { AuthenticatedUserProfile } from '../../utils/authStorage';
import {
  WEEKDAY_OPTIONS,
  canManageOfficeSecurityConfig,
  formatOfficeModeLabel,
  validateOfficeScheduleForm,
} from '../../utils/officeSecurityHelpers';

interface OfficeScheduleTabProps {
  currentUser: AuthenticatedUserProfile;
  onChanged?: () => void;
}

export const OfficeScheduleTab: React.FC<OfficeScheduleTabProps> = ({
  currentUser,
  onChanged,
}) => {
  const isAdmin = canManageOfficeSecurityConfig(currentUser);
  const [schedules, setSchedules] = useState<OfficeSecuritySchedule[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selectedIdRef = useRef<string | null>(null);
  selectedIdRef.current = selectedId;
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Form fields (default: 10:00-22:00 open, 22:00-06:00 restricted)
  const [name, setName] = useState('Default Office Hours');
  const [officeLocation, setOfficeLocation] = useState('');
  const [openingTime, setOpeningTime] = useState('10:00');
  const [closingTime, setClosingTime] = useState('22:00');
  const [restrictedStartTime, setRestrictedStartTime] = useState('22:00');
  const [restrictedEndTime, setRestrictedEndTime] = useState('06:00');
  const [timezoneName, setTimezoneName] = useState('Asia/Kolkata');
  const [workingDays, setWorkingDays] = useState<number[]>([0, 1, 2, 3, 4, 5]);
  const [holidays, setHolidays] = useState<string[]>([]);
  const [newHoliday, setNewHoliday] = useState('');
  const [exceptions, setExceptions] = useState<OfficeSecurityTempException[]>([]);
  const [excStart, setExcStart] = useState('');
  const [excEnd, setExcEnd] = useState('');
  const [excMode, setExcMode] = useState<'armed' | 'disarmed' | 'maintenance'>('disarmed');
  const [excLabel, setExcLabel] = useState('');
  const [isDefault, setIsDefault] = useState(true);
  const [enabled, setEnabled] = useState(true);
  const [notes, setNotes] = useState('');
  const [saving, setSaving] = useState(false);

  // Manual override
  const [overrideMode, setOverrideMode] = useState<OfficeSecurityOverrideMode>('auto');
  const [overrideUntil, setOverrideUntil] = useState('');

  // Live evaluator
  const [evalTs, setEvalTs] = useState('');
  const [evalResult, setEvalResult] = useState<OfficeSecurityModeStatus | null>(null);

  const hydrateForm = useCallback((s: OfficeSecuritySchedule) => {
    setSelectedId(s.id);
    setName(s.name);
    setOfficeLocation(s.officeLocation || '');
    setOpeningTime(s.openingTime);
    setClosingTime(s.closingTime);
    setRestrictedStartTime(s.restrictedStartTime);
    setRestrictedEndTime(s.restrictedEndTime);
    setTimezoneName(s.timezoneName);
    setWorkingDays(s.workingDays);
    setHolidays(s.holidays);
    setExceptions(s.temporaryExceptions);
    setIsDefault(s.isDefault);
    setEnabled(s.enabled);
    setNotes(s.notes || '');
    setOverrideMode(s.manualOverrideMode);
    setOverrideUntil(s.manualOverrideUntil ? s.manualOverrideUntil.slice(0, 16) : '');
  }, []);

  const loadSchedules = useCallback(
    async (forceSelectFirst = false) => {
      setLoading(true);
      setError(null);
      try {
        const list = await apiBridge.listOfficeSecuritySchedules();
        setSchedules(list);
        if (list.length > 0 && (forceSelectFirst || !selectedIdRef.current)) {
          hydrateForm(list[0]);
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Unable to load office schedules.');
      } finally {
        setLoading(false);
      }
    },
    [hydrateForm]
  );

  useEffect(() => {
    void loadSchedules();
  }, [loadSchedules]);

  const startNewSchedule = () => {
    setSelectedId(null);
    setName('');
    setOfficeLocation('');
    setOpeningTime('10:00');
    setClosingTime('22:00');
    setRestrictedStartTime('22:00');
    setRestrictedEndTime('06:00');
    setTimezoneName('Asia/Kolkata');
    setWorkingDays([0, 1, 2, 3, 4, 5]);
    setHolidays([]);
    setExceptions([]);
    setIsDefault(schedules.length === 0);
    setEnabled(true);
    setNotes('');
    setOverrideMode('auto');
    setOverrideUntil('');
    setNotice(null);
    setError(null);
  };

  const toggleDay = (day: number) => {
    setWorkingDays((prev) =>
      prev.includes(day) ? prev.filter((d) => d !== day) : [...prev, day].sort((a, b) => a - b)
    );
  };

  const addHoliday = () => {
    const clean = newHoliday.trim();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(clean)) {
      setError('Holiday date must use YYYY-MM-DD format.');
      return;
    }
    if (!holidays.includes(clean)) {
      setHolidays((prev) => [...prev, clean].sort());
    }
    setNewHoliday('');
    setError(null);
  };

  const addException = () => {
    if (!excStart || !excEnd) {
      setError('Provide both start and end date-times for a temporary exception.');
      return;
    }
    setExceptions((prev) => [
      ...prev,
      {
        start_iso: new Date(excStart).toISOString(),
        end_iso: new Date(excEnd).toISOString(),
        mode: excMode,
        label: excLabel.trim() || `${excMode} exception`,
      },
    ]);
    setExcStart('');
    setExcEnd('');
    setExcLabel('');
    setError(null);
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    const err = validateOfficeScheduleForm({
      name,
      openingTime,
      closingTime,
      restrictedStartTime,
      restrictedEndTime,
      timezoneName,
      workingDays,
    });
    if (err) {
      setError(err);
      return;
    }
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const payload = {
        name: name.trim(),
        officeLocation: officeLocation.trim() || null,
        openingTime: openingTime.trim(),
        closingTime: closingTime.trim(),
        restrictedStartTime: restrictedStartTime.trim(),
        restrictedEndTime: restrictedEndTime.trim(),
        timezoneName: timezoneName.trim(),
        workingDays,
        holidays,
        temporaryExceptions: exceptions,
        enabled,
        isDefault,
        notes: notes.trim() || null,
      };
      const saved = selectedId
        ? await apiBridge.updateOfficeSecuritySchedule(selectedId, payload)
        : await apiBridge.createOfficeSecuritySchedule(payload);
      setNotice(`Schedule '${saved.name}' saved.`);
      const refreshed = await apiBridge.listOfficeSecuritySchedules();
      setSchedules(refreshed);
      hydrateForm(saved);
      onChanged?.();
    } catch (saveErr) {
      setError(saveErr instanceof Error ? saveErr.message : 'Unable to save schedule.');
    } finally {
      setSaving(false);
    }
  };

  const handleApplyOverride = async () => {
    if (!selectedId) return;
    setError(null);
    setNotice(null);
    try {
      const untilIso = overrideUntil ? new Date(overrideUntil).toISOString() : null;
      const updated = await apiBridge.setOfficeSecurityScheduleOverride(
        selectedId,
        overrideMode,
        untilIso
      );
      hydrateForm(updated);
      setNotice(`Manual security override set to '${updated.manualOverrideMode}'.`);
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to apply manual override.');
    }
  };

  const handleDelete = async (id: string) => {
    setError(null);
    setNotice(null);
    try {
      await apiBridge.deleteOfficeSecuritySchedule(id);
      setNotice('Schedule deleted.');
      const deletingSelected = selectedIdRef.current === id;
      if (deletingSelected) {
        setSelectedId(null);
        selectedIdRef.current = null;
      }
      await loadSchedules(deletingSelected);
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to delete schedule.');
    }
  };

  const handleEvaluate = async () => {
    setError(null);
    try {
      const res = await apiBridge.evaluateOfficeSecuritySchedule({
        scheduleId: selectedId,
        timestampIso: evalTs ? new Date(evalTs).toISOString() : null,
      });
      setEvalResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to evaluate schedule.');
    }
  };

  const evalDisplay = formatOfficeModeLabel(evalResult);

  return (
    <div className="space-y-5">
      <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-white">Office Hours & Restricted Schedules</h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Supports overnight restricted windows (e.g., 22:00–06:00), timezones, holidays,
            temporary exceptions, and manual overrides.
          </p>
        </div>
        {isAdmin && (
          <button
            type="button"
            onClick={startNewSchedule}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-medium text-white self-start sm:self-auto"
          >
            <Plus className="w-3.5 h-3.5" />
            New Schedule
          </button>
        )}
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

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        {/* Saved schedules list */}
        <div className="space-y-3">
          <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4 space-y-2">
            <h3 className="text-sm font-semibold text-white">
              Saved Schedules ({schedules.length})
            </h3>
            {loading ? (
              <div className="text-xs text-slate-400 py-4 text-center">Loading schedules...</div>
            ) : schedules.length === 0 ? (
              <div className="text-xs text-slate-400 border border-dashed border-slate-800 rounded-xl p-4 text-center">
                No schedule saved yet. The backend uses the default 10:00–22:00 open / 22:00–06:00
                restricted policy until you save one.
              </div>
            ) : (
              schedules.map((s) => (
                <div
                  key={s.id}
                  onClick={() => hydrateForm(s)}
                  className={`p-3 rounded-xl border cursor-pointer transition ${
                    selectedId === s.id
                      ? 'bg-slate-800/90 border-emerald-500/60'
                      : 'bg-slate-950/70 border-slate-800 hover:border-slate-700'
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="text-xs font-semibold text-white truncate">{s.name}</div>
                      <div className="text-[11px] font-mono text-slate-400 mt-0.5">
                        Open {s.openingTime}–{s.closingTime} · Armed {s.restrictedStartTime}–
                        {s.restrictedEndTime}
                      </div>
                      <div className="text-[10px] font-mono text-sky-400 mt-0.5">
                        {s.timezoneName} · override: {s.manualOverrideMode}
                        {s.isDefault ? ' · DEFAULT' : ''}
                      </div>
                    </div>
                    {isAdmin && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          void handleDelete(s.id);
                        }}
                        className="p-1 rounded hover:bg-red-950 text-red-300"
                        title="Delete schedule"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                </div>
              ))
            )}
          </div>

          {/* Live Schedule Evaluator */}
          <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4 space-y-3 text-xs">
            <div className="flex items-center gap-2 text-white font-semibold">
              <Clock className="w-4 h-4 text-sky-400" />
              Live Schedule Evaluator
            </div>
            <label className="space-y-1 block">
              <span className="text-slate-400">Test Timestamp (leave blank for now)</span>
              <input
                type="datetime-local"
                value={evalTs}
                onChange={(e) => setEvalTs(e.target.value)}
                className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono"
              />
            </label>
            <button
              type="button"
              onClick={() => void handleEvaluate()}
              className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg bg-sky-600 hover:bg-sky-500 text-white font-medium"
            >
              <Play className="w-3.5 h-3.5" />
              Evaluate Mode
            </button>
            {evalResult && (
              <div className="rounded-xl bg-slate-950 border border-slate-800 p-3 space-y-1">
                <div className="font-semibold text-white">{evalDisplay.label}</div>
                <div className="text-[11px] font-mono text-slate-400">
                  Local: {evalResult.localTimestampIso} ({evalResult.timezoneName})
                </div>
                <div className="text-[11px] text-slate-300">{evalResult.reason}</div>
              </div>
            )}
          </div>
        </div>

        {/* Schedule Form + Manual Override */}
        <div className="xl:col-span-2 space-y-4">
          <form
            onSubmit={handleSave}
            className="bg-slate-900 border border-slate-800/80 rounded-2xl p-5 space-y-4 text-xs"
          >
            <h3 className="text-sm font-semibold text-white">
              {selectedId ? 'Edit Selected Schedule' : 'Create Office Schedule'}
            </h3>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <label className="space-y-1">
                <span className="text-slate-400">Schedule Name *</span>
                <input
                  disabled={!isAdmin}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white disabled:opacity-60"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Office Location (optional)</span>
                <input
                  disabled={!isAdmin}
                  value={officeLocation}
                  onChange={(e) => setOfficeLocation(e.target.value)}
                  placeholder="Head Office"
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white disabled:opacity-60"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Opening Time (HH:MM)</span>
                <input
                  disabled={!isAdmin}
                  value={openingTime}
                  onChange={(e) => setOpeningTime(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono disabled:opacity-60"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Closing Time (HH:MM)</span>
                <input
                  disabled={!isAdmin}
                  value={closingTime}
                  onChange={(e) => setClosingTime(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono disabled:opacity-60"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Restricted Start (HH:MM)</span>
                <input
                  disabled={!isAdmin}
                  value={restrictedStartTime}
                  onChange={(e) => setRestrictedStartTime(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono disabled:opacity-60"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Restricted End (HH:MM, overnight ok)</span>
                <input
                  disabled={!isAdmin}
                  value={restrictedEndTime}
                  onChange={(e) => setRestrictedEndTime(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono disabled:opacity-60"
                />
              </label>
              <label className="space-y-1 sm:col-span-2">
                <span className="text-slate-400">IANA Timezone</span>
                <input
                  disabled={!isAdmin}
                  value={timezoneName}
                  onChange={(e) => setTimezoneName(e.target.value)}
                  placeholder="Asia/Kolkata"
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono disabled:opacity-60"
                />
              </label>
            </div>

            <div className="space-y-1.5">
              <span className="text-slate-400">Working Days</span>
              <div className="flex flex-wrap gap-1.5">
                {WEEKDAY_OPTIONS.map((w) => {
                  const active = workingDays.includes(w.day);
                  return (
                    <button
                      key={w.day}
                      type="button"
                      disabled={!isAdmin}
                      onClick={() => toggleDay(w.day)}
                      className={`px-3 py-1.5 rounded-lg border font-mono text-[11px] transition ${
                        active
                          ? 'bg-emerald-600/80 border-emerald-500 text-white'
                          : 'bg-slate-950 border-slate-800 text-slate-400'
                      }`}
                    >
                      {w.short}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Holidays */}
            <div className="space-y-2">
              <div className="flex items-center gap-1.5 text-slate-400">
                <Calendar className="w-3.5 h-3.5" />
                <span>Holidays (treated as closed / armed)</span>
              </div>
              {isAdmin && (
                <div className="flex gap-2">
                  <input
                    type="date"
                    value={newHoliday}
                    onChange={(e) => setNewHoliday(e.target.value)}
                    className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-white font-mono"
                  />
                  <button
                    type="button"
                    onClick={addHoliday}
                    className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200"
                  >
                    Add Holiday
                  </button>
                </div>
              )}
              <div className="flex flex-wrap gap-1.5">
                {holidays.map((h) => (
                  <span
                    key={h}
                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-800 font-mono text-[11px] text-slate-200"
                  >
                    {h}
                    {isAdmin && (
                      <button
                        type="button"
                        onClick={() => setHolidays((prev) => prev.filter((x) => x !== h))}
                        className="text-slate-500 hover:text-red-300"
                      >
                        ×
                      </button>
                    )}
                  </span>
                ))}
                {holidays.length === 0 && (
                  <span className="text-[11px] text-slate-500">No holidays added.</span>
                )}
              </div>
            </div>

            {/* Temporary Exceptions */}
            <div className="space-y-2">
              <span className="text-slate-400">Temporary Schedule Exceptions</span>
              {isAdmin && (
                <div className="grid grid-cols-1 sm:grid-cols-4 gap-2">
                  <input
                    type="datetime-local"
                    value={excStart}
                    onChange={(e) => setExcStart(e.target.value)}
                    className="rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-white font-mono"
                  />
                  <input
                    type="datetime-local"
                    value={excEnd}
                    onChange={(e) => setExcEnd(e.target.value)}
                    className="rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-white font-mono"
                  />
                  <select
                    value={excMode}
                    onChange={(e) =>
                      setExcMode(e.target.value as 'armed' | 'disarmed' | 'maintenance')
                    }
                    className="rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-white"
                  >
                    <option value="disarmed">Disarmed</option>
                    <option value="maintenance">Maintenance</option>
                    <option value="armed">Armed</option>
                  </select>
                  <button
                    type="button"
                    onClick={addException}
                    className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200"
                  >
                    Add Exception
                  </button>
                </div>
              )}
              <div className="space-y-1.5">
                {exceptions.map((ex, idx) => (
                  <div
                    key={idx}
                    className="flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 font-mono text-[11px] text-slate-300"
                  >
                    <span className="truncate">
                      {ex.mode.toUpperCase()} · {ex.start_iso.slice(0, 16)} →{' '}
                      {ex.end_iso.slice(0, 16)} ({ex.label})
                    </span>
                    {isAdmin && (
                      <button
                        type="button"
                        onClick={() => setExceptions((prev) => prev.filter((_, i) => i !== idx))}
                        className="text-red-300 hover:text-red-200 shrink-0"
                      >
                        Remove
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </div>

            <div className="flex items-center gap-4 text-[11px] text-slate-300">
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  disabled={!isAdmin}
                  checked={isDefault}
                  onChange={(e) => setIsDefault(e.target.checked)}
                />
                Default schedule
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  disabled={!isAdmin}
                  checked={enabled}
                  onChange={(e) => setEnabled(e.target.checked)}
                />
                Enabled
              </label>
            </div>

            {isAdmin && (
              <button
                type="submit"
                disabled={saving}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold disabled:opacity-50"
              >
                <Check className="w-3.5 h-3.5" />
                {saving ? 'Saving...' : selectedId ? 'Update Schedule' : 'Create Schedule'}
              </button>
            )}
          </form>

          {/* Manual Override Card */}
          {isAdmin && selectedId && (
            <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-5 space-y-3 text-xs">
              <div className="flex items-center gap-2 text-sm font-semibold text-white">
                <Shield className="w-4 h-4 text-amber-400" />
                Manual Security Override
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 items-end">
                <label className="space-y-1">
                  <span className="text-slate-400">Override Mode</span>
                  <select
                    value={overrideMode}
                    onChange={(e) =>
                      setOverrideMode(e.target.value as OfficeSecurityOverrideMode)
                    }
                    className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                  >
                    <option value="auto">Automatic (follow schedule)</option>
                    <option value="armed">Force Armed</option>
                    <option value="disarmed">Force Disarmed</option>
                    <option value="maintenance">Maintenance Mode</option>
                  </select>
                </label>
                <label className="space-y-1">
                  <span className="text-slate-400">Expires At (optional)</span>
                  <input
                    type="datetime-local"
                    disabled={overrideMode === 'auto'}
                    value={overrideUntil}
                    onChange={(e) => setOverrideUntil(e.target.value)}
                    className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono disabled:opacity-40"
                  />
                </label>
                <button
                  type="button"
                  onClick={() => void handleApplyOverride()}
                  className="px-4 py-2 rounded-lg bg-amber-600 hover:bg-amber-500 text-white font-semibold"
                >
                  Apply Override
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
