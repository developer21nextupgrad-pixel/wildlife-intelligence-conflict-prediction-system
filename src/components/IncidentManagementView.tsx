import React, { useEffect, useState } from 'react';
import {
  Incident,
  SpeciesType,
  IncidentSeverity,
  IncidentType,
  IncidentStatus,
} from '../types';
import {
  Plus,
  Search,
  Download,
  FileSpreadsheet,
  X,
  CheckCircle2,
  AlertCircle,
  Camera,
  RotateCcw,
  Pencil,
  Upload,
} from 'lucide-react';
import { formatCoordinates } from '../utils/conflictCalculations';
import { DIVISION_OPTIONS, validateIncidentInput } from '../utils/wicpsFilters';
import { escapeSafeCsvCell, getVerificationStatusMeta } from '../utils/dataReadinessHelpers';

interface IncidentFormState {
  species: SpeciesType | '';
  dateTime: string;
  latitude: string;
  longitude: string;
  village: string;
  district: string;
  forestRange: string;
  incidentType: IncidentType | '';
  severity: IncidentSeverity | '';
  humanInjury: Incident['humanInjury'] | '';
  humanInjuriesCount: string;
  livestockLossCount: string;
  cropDamageEstimatedAcres: string;
  cropType: string;
  description: string;
  imageUrl: string;
  status: IncidentStatus | '';
  reportedBy: string;
  assignedOfficer: string;
  actionTaken: string;
}

function buildEmptyIncidentForm(): IncidentFormState {
  return {
    species: '',
    dateTime: '',
    latitude: '',
    longitude: '',
    village: '',
    district: '',
    forestRange: '',
    incidentType: '',
    severity: '',
    humanInjury: '',
    humanInjuriesCount: '',
    livestockLossCount: '',
    cropDamageEstimatedAcres: '',
    cropType: '',
    description: '',
    imageUrl: '',
    status: '',
    reportedBy: '',
    assignedOfficer: '',
    actionTaken: '',
  };
}

function toDatetimeLocalValue(iso: string): string {
  const parsed = Date.parse(iso);
  if (Number.isNaN(parsed)) return '';
  const d = new Date(parsed);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function buildFormFromIncident(incident: Incident): IncidentFormState {
  return {
    species: incident.species,
    dateTime: toDatetimeLocalValue(incident.dateTime),
    latitude: String(incident.latitude),
    longitude: String(incident.longitude),
    village: incident.village,
    district: incident.district || '',
    forestRange: incident.forestRange,
    incidentType: incident.incidentType,
    severity: incident.severity,
    humanInjury: incident.humanInjury,
    humanInjuriesCount: String(incident.humanInjuriesCount ?? 0),
    livestockLossCount: String(incident.livestockLossCount ?? 0),
    cropDamageEstimatedAcres: String(incident.cropDamageEstimatedAcres ?? 0),
    cropType: incident.cropType || '',
    description: incident.description,
    imageUrl: incident.imageUrl || '',
    status: incident.status,
    reportedBy: incident.reportedBy,
    assignedOfficer: incident.assignedOfficer || '',
    actionTaken: incident.actionTaken || '',
  };
}

interface IncidentManagementViewProps {
  incidents: Incident[];
  totalUnfilteredCount?: number;
  selectedDistrict?: string;
  dateRange?: string;
  onResetGlobalFilters?: () => void;
  globalSearchQuery?: string;
  onGlobalSearchChange?: (query: string) => void;
  onAddIncident: (incident: Omit<Incident, 'id' | 'incidentCode'>) => Promise<void>;
  onUpdateIncident?: (
    id: string,
    updates: Partial<Omit<Incident, 'id' | 'incidentCode'>>
  ) => Promise<void>;
  onUpdateStatus: (id: string, status: IncidentStatus, officer?: string) => Promise<void>;
  onDeleteIncident?: (id: string) => Promise<void>;
  onOpenBulkImport?: () => void;
  isApiLoading?: boolean;
  apiError?: string | null;
  onRetrySync?: () => void;
  isModalOpen: boolean;
  setIsModalOpen: (open: boolean) => void;
}

export const IncidentManagementView: React.FC<IncidentManagementViewProps> = ({
  incidents,
  totalUnfilteredCount,
  selectedDistrict,
  dateRange,
  onResetGlobalFilters,
  globalSearchQuery = '',
  onGlobalSearchChange,
  onAddIncident,
  onUpdateIncident,
  onUpdateStatus,
  onDeleteIncident,
  onOpenBulkImport,
  isApiLoading = false,
  apiError = null,
  onRetrySync,
  isModalOpen,
  setIsModalOpen,
}) => {
  // Search & Filter States
  const [searchTerm, setSearchTerm] = useState(globalSearchQuery);
  const [filterSpecies, setFilterSpecies] = useState('All');
  const [filterStatus, setFilterStatus] = useState('All');
  const [filterSeverity, setFilterSeverity] = useState('All');

  // Sync local search input whenever global search query changes
  useEffect(() => {
    setSearchTerm(globalSearchQuery);
  }, [globalSearchQuery]);

  // Selected incident for detail view / edit mode
  const [viewIncident, setViewIncident] = useState<Incident | null>(null);
  const [editingIncident, setEditingIncident] = useState<Incident | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [docketError, setDocketError] = useState<string | null>(null);
  const [isUpdatingStatus, setIsUpdatingStatus] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [actionFeedback, setActionFeedback] = useState<{
    type: 'success' | 'error';
    message: string;
  } | null>(null);

  // Form State
  const [formData, setFormData] = useState<IncidentFormState>(buildEmptyIncidentForm);

  const [formErrors, setFormErrors] = useState<Record<string, string>>({});
  const [isSubmitting, setIsSubmitting] = useState(false);

  useEffect(() => {
    if (isModalOpen && !editingIncident) {
      setFormData(buildEmptyIncidentForm());
      setFormErrors({});
      setFormError(null);
    }
  }, [isModalOpen, editingIncident]);

  const handleSearchInputChange = (val: string) => {
    setSearchTerm(val);
    onGlobalSearchChange?.(val);
  };

  // Filtered List
  const filtered = incidents.filter((inc) => {
    if (filterSpecies !== 'All' && inc.species !== filterSpecies) return false;
    if (filterStatus !== 'All' && inc.status !== filterStatus) return false;
    if (filterSeverity !== 'All' && inc.severity !== filterSeverity) return false;
    if (searchTerm.trim()) {
      const q = searchTerm.trim().toLowerCase();
      const match =
        `${inc.incidentCode} ${inc.species} ${inc.village} ${inc.forestRange} ${inc.description} ${inc.incidentType}`.toLowerCase();
      if (!match.includes(q)) return false;
    }
    return true;
  });

  const validateForm = () => {
    const latNum = Number.parseFloat(formData.latitude);
    const lngNum = Number.parseFloat(formData.longitude);
    const cropAcresNum =
      formData.cropDamageEstimatedAcres.trim() === ''
        ? 0
        : Number.parseFloat(formData.cropDamageEstimatedAcres);
    const injuriesCountNum =
      formData.humanInjuriesCount.trim() === '' ? 0 : Number(formData.humanInjuriesCount);
    const livestockCountNum =
      formData.livestockLossCount.trim() === '' ? 0 : Number(formData.livestockLossCount);

    const errors = validateIncidentInput({
      species: formData.species,
      incidentType: formData.incidentType,
      dateTime: formData.dateTime,
      severity: formData.severity,
      village: formData.village,
      district: formData.district,
      forestRange: formData.forestRange,
      humanInjury: formData.humanInjury,
      humanInjuriesCount: injuriesCountNum,
      livestockLossCount: livestockCountNum,
      status: formData.status,
      reportedBy: formData.reportedBy,
      description: formData.description,
      latitude: latNum,
      longitude: lngNum,
      cropDamageEstimatedAcres: cropAcresNum,
    });
    setFormErrors(errors);
    if (Object.keys(errors).length > 0) {
      setFormError('Please correct the highlighted fields before submitting the incident record.');
      return false;
    }
    setFormError(null);
    return true;
  };

  const openCreateModal = () => {
    setEditingIncident(null);
    setFormData(buildEmptyIncidentForm());
    setFormErrors({});
    setFormError(null);
    setIsModalOpen(true);
  };

  const openEditModal = (incident: Incident) => {
    setViewIncident(null);
    setConfirmDeleteId(null);
    setDocketError(null);
    setEditingIncident(incident);
    setFormData(buildFormFromIncident(incident));
    setFormErrors({});
    setFormError(null);
    setIsModalOpen(true);
  };

  const handleCloseModal = () => {
    if (isSubmitting) return;
    setIsModalOpen(false);
    setEditingIncident(null);
    setFormData(buildEmptyIncidentForm());
    setFormErrors({});
    setFormError(null);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isSubmitting || !validateForm()) return;

    const latNum = Number.parseFloat(formData.latitude);
    const lngNum = Number.parseFloat(formData.longitude);
    const cropAcresNum =
      formData.cropDamageEstimatedAcres.trim() === ''
        ? 0
        : Number.parseFloat(formData.cropDamageEstimatedAcres);
    const injuriesCountNum =
      formData.humanInjuriesCount.trim() === '' ? 0 : Number(formData.humanInjuriesCount);
    const livestockCountNum =
      formData.livestockLossCount.trim() === '' ? 0 : Number(formData.livestockLossCount);

    const payload: Omit<Incident, 'id' | 'incidentCode'> = {
      species: formData.species as SpeciesType,
      dateTime: formData.dateTime,
      latitude: latNum,
      longitude: lngNum,
      village: formData.village.trim(),
      district: formData.district.trim(),
      forestRange: formData.forestRange.trim(),
      incidentType: formData.incidentType as IncidentType,
      severity: formData.severity as IncidentSeverity,
      humanInjury: formData.humanInjury as Incident['humanInjury'],
      humanInjuriesCount: injuriesCountNum,
      livestockLossCount: livestockCountNum,
      cropDamageEstimatedAcres: cropAcresNum,
      cropType: formData.cropType.trim() || undefined,
      description: formData.description.trim(),
      imageUrl: formData.imageUrl.trim() || undefined,
      status: formData.status as IncidentStatus,
      reportedBy: formData.reportedBy.trim(),
      assignedOfficer: formData.assignedOfficer.trim() || undefined,
      actionTaken: formData.actionTaken.trim() || undefined,
    };

    try {
      setIsSubmitting(true);
      setFormError(null);
      if (editingIncident && onUpdateIncident) {
        await onUpdateIncident(editingIncident.id, payload);
        setActionFeedback({
          type: 'success',
          message: `Incident ${editingIncident.incidentCode} updated in PostgreSQL/PostGIS database.`,
        });
      } else {
        await onAddIncident(payload);
        setActionFeedback({
          type: 'success',
          message: 'Incident record persisted to PostgreSQL/PostGIS database.',
        });
      }
      setIsModalOpen(false);
      setEditingIncident(null);
      setFormErrors({});
      setFormError(null);
      setFormData(buildEmptyIncidentForm());
    } catch (err) {
      setFormError(
        err instanceof Error
          ? err.message
          : 'Failed to save incident record to backend API. Your form inputs have been preserved.'
      );
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleExportCSV = () => {
    const headers = [
      'IncidentCode',
      'Species',
      'DateTime',
      'Latitude',
      'Longitude',
      'Village',
      'Type',
      'Severity',
      'HumanInjury',
      'CropAcres',
      'Status',
      'VerificationStatus',
      'OriginalSource',
    ];
    const rows = filtered.map((i) =>
      [
        i.incidentCode,
        i.species,
        i.dateTime,
        i.latitude,
        i.longitude,
        i.village,
        i.incidentType,
        i.severity,
        i.humanInjury,
        i.cropDamageEstimatedAcres,
        i.status,
        i.isDemo ? 'DEMO' : i.verificationStatus || 'PENDING',
        i.originalSource || (i.isDemo ? 'synthetic_demo_seed' : 'manual_entry'),
      ].map((cell) => escapeSafeCsvCell(cell))
    );

    const csvBody = [headers.join(','), ...rows.map((e) => e.join(','))].join('\n');
    const blob = new Blob([csvBody], { type: 'text/csv;charset=utf-8;' });
    const blobUrl = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.setAttribute('href', blobUrl);
    link.setAttribute('download', `WICPS_Incidents_${new Date().toISOString().slice(0, 10)}.csv`);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(blobUrl);
  };

  const isGloballyFiltered =
    totalUnfilteredCount !== undefined && incidents.length < totalUnfilteredCount;

  return (
    <div className="p-4 sm:p-6 lg:p-8 space-y-6 max-w-7xl mx-auto">
      {/* Header bar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-slate-800 pb-4">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-emerald-400 font-bold uppercase tracking-wider">
            <span>Forest Department Incident Desk</span>
            <span className="w-1.5 h-1.5 rounded-full bg-emerald-500"></span>
            <span>Official Register</span>
          </div>
          <h2 className="text-xl sm:text-2xl font-extrabold text-white tracking-tight">
            Human-Wildlife Conflict Incident Management
          </h2>
          <p className="text-xs sm:text-sm text-slate-400">
            Log, verify, investigate and track mitigation actions for wildlife incursions and depredations.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {onOpenBulkImport && (
            <button
              type="button"
              onClick={onOpenBulkImport}
              className="flex items-center gap-1.5 bg-slate-900 hover:bg-slate-800 text-emerald-300 text-xs sm:text-sm font-semibold px-3 py-2 rounded-lg border border-emerald-700/60 shadow-xs transition"
            >
              <Upload className="w-4 h-4 text-emerald-400" />
              <span>Bulk Import CSV/Excel</span>
            </button>
          )}
          <button
            type="button"
            onClick={handleExportCSV}
            className="flex items-center gap-1.5 bg-slate-900 hover:bg-slate-800 text-slate-200 text-xs sm:text-sm font-semibold px-3 py-2 rounded-lg border border-slate-700 shadow-xs transition"
          >
            <Download className="w-4 h-4 text-slate-400" />
            <span>Export CSV</span>
          </button>
          <button
            type="button"
            onClick={openCreateModal}
            className="flex items-center gap-1.5 bg-emerald-600 hover:bg-emerald-500 text-white text-xs sm:text-sm font-semibold px-3.5 py-2 rounded-lg shadow-sm transition border border-emerald-400/30"
          >
            <Plus className="w-4 h-4" />
            <span>Record New Incident</span>
          </button>
        </div>
      </div>

      {/* Action Feedback Banner */}
      {actionFeedback && (
        <div
          role={actionFeedback.type === 'error' ? 'alert' : 'status'}
          className={`px-4 py-3 rounded-xl flex items-center justify-between gap-2 text-xs font-semibold border ${
            actionFeedback.type === 'success'
              ? 'bg-emerald-950/80 border-emerald-700/70 text-emerald-200'
              : 'bg-red-950/80 border-red-700/70 text-red-200'
          }`}
        >
          <div className="flex items-center gap-2">
            {actionFeedback.type === 'success' ? (
              <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
            ) : (
              <AlertCircle className="w-4 h-4 text-red-400 shrink-0" />
            )}
            <span>{actionFeedback.message}</span>
          </div>
          <button
            type="button"
            onClick={() => setActionFeedback(null)}
            aria-label="Dismiss notification"
            className="opacity-75 hover:opacity-100 p-0.5"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* Global filter notice when global division/date filter hides records */}
      {isGloballyFiltered && (
        <div className="bg-slate-900 border border-emerald-800/60 px-4 py-2.5 rounded-xl flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="text-slate-300">
            Showing <strong className="text-white font-mono">{incidents.length}</strong> of{' '}
            <strong className="text-white font-mono">{totalUnfilteredCount}</strong> incidents under active global filter (
            <span className="text-emerald-300">{selectedDistrict}</span> •{' '}
            <span className="font-mono text-slate-200">{dateRange}</span>).
          </span>
          {onResetGlobalFilters && (
            <button
              onClick={onResetGlobalFilters}
              className="flex items-center gap-1 text-emerald-400 hover:text-emerald-300 font-semibold"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              <span>Reset Global Filter</span>
            </button>
          )}
        </div>
      )}

      {/* Filter and Search Bar */}
      <div className="bg-slate-900 p-4 rounded-xl border border-slate-800 shadow-xs flex flex-wrap items-center justify-between gap-3 text-xs">
        <div className="relative flex-1 min-w-[240px]">
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
          <input
            type="text"
            aria-label="Filter incidents search"
            placeholder="Search code, species, village, range, description..."
            value={searchTerm}
            onChange={(e) => handleSearchInputChange(e.target.value)}
            className="w-full pl-9 pr-8 py-2 bg-slate-950 border border-slate-700 rounded-lg text-slate-200 placeholder-slate-500 text-xs focus:ring-1 focus:ring-emerald-500 focus:outline-hidden"
          />
          {searchTerm && (
            <button
              type="button"
              onClick={() => handleSearchInputChange('')}
              aria-label="Clear incident search"
              className="absolute right-2.5 top-2 text-slate-400 hover:text-white"
            >
              <X className="w-4 h-4" />
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Filter incidents by species"
            value={filterSpecies}
            onChange={(e) => setFilterSpecies(e.target.value)}
            className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-slate-200 font-medium focus:ring-1 focus:ring-emerald-500 focus:outline-hidden"
          >
            <option value="All">All Species</option>
            <option value="Asian Elephant">Asian Elephant</option>
            <option value="Bengal Tiger">Bengal Tiger</option>
            <option value="Indian Leopard">Indian Leopard</option>
            <option value="Sloth Bear">Sloth Bear</option>
            <option value="Wild Boar">Wild Boar</option>
            <option value="Gaur">Gaur</option>
          </select>

          <select
            aria-label="Filter incidents by severity"
            value={filterSeverity}
            onChange={(e) => setFilterSeverity(e.target.value)}
            className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-slate-200 font-medium focus:ring-1 focus:ring-emerald-500 focus:outline-hidden"
          >
            <option value="All">All Severity</option>
            <option value="Critical">Critical</option>
            <option value="High">High</option>
            <option value="Moderate">Moderate</option>
            <option value="Low">Low</option>
          </select>

          <select
            aria-label="Filter incidents by status"
            value={filterStatus}
            onChange={(e) => setFilterStatus(e.target.value)}
            className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-slate-200 font-medium focus:ring-1 focus:ring-emerald-500 focus:outline-hidden"
          >
            <option value="All">All Statuses</option>
            <option value="Reported">Reported</option>
            <option value="Verified">Verified</option>
            <option value="Patrol Dispatched">Patrol Dispatched</option>
            <option value="Under Control">Under Control</option>
            <option value="Resolved">Resolved</option>
            <option value="Closed">Closed</option>
          </select>
        </div>
      </div>

      {/* Incidents Table */}
      <div className="bg-slate-900 rounded-xl border border-slate-800 shadow-xs overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs text-slate-300">
            <thead className="bg-slate-950 border-b border-slate-800 text-slate-400 font-bold uppercase tracking-wider text-[10px] font-mono">
              <tr>
                <th className="py-3 px-4">Incident Code</th>
                <th className="py-3 px-4">Species & Type</th>
                <th className="py-3 px-4">Village & Range</th>
                <th className="py-3 px-4">Coordinates</th>
                <th className="py-3 px-4">Impact / Damage</th>
                <th className="py-3 px-4">Severity</th>
                <th className="py-3 px-4">Status</th>
                <th className="py-3 px-4 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80">
              {isApiLoading && incidents.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-12 text-center text-slate-400">
                    <p className="font-semibold text-white">Loading incident records from FastAPI + PostGIS...</p>
                  </td>
                </tr>
              ) : filtered.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-12 text-center text-slate-400">
                    <FileSpreadsheet className="w-8 h-8 text-slate-500 mx-auto mb-2" />
                    <p className="font-semibold text-white">
                      {apiError ? 'Incident records unavailable (Backend offline)' : 'No incidents found'}
                    </p>
                    <p className="text-slate-400 text-[11px] mt-0.5">
                      {apiError
                        ? 'Ensure the FastAPI + PostgreSQL backend is running and click Retry Backend Sync.'
                        : 'Try adjusting your search query, table filters, or global division/date filter.'}
                    </p>
                    {apiError && onRetrySync && (
                      <button
                        type="button"
                        onClick={onRetrySync}
                        className="mt-3 px-3 py-1.5 bg-slate-800 hover:bg-slate-700 text-emerald-300 rounded-lg font-semibold text-xs"
                      >
                        Retry Backend Sync
                      </button>
                    )}
                  </td>
                </tr>
              ) : (
                filtered.map((incident) => (
                  <tr key={incident.id} className="hover:bg-slate-800/40 transition">
                    <td className="py-3 px-4 font-mono font-bold text-white">
                      <div className="flex flex-col gap-1">
                        <span>{incident.incidentCode}</span>
                        <div className="flex flex-wrap items-center gap-1">
                          {incident.isDemo ? (
                            <span className="inline-block w-fit px-1.5 py-0.5 rounded text-[9px] font-bold uppercase tracking-wider bg-amber-950/80 text-amber-300 border border-amber-800/60">
                              SYNTHETIC / DEMO
                            </span>
                          ) : (
                            <span
                              className={`inline-block w-fit px-1.5 py-0.5 rounded text-[9px] font-bold uppercase tracking-wider border ${
                                getVerificationStatusMeta(incident.verificationStatus).toneClass
                              }`}
                            >
                              {getVerificationStatusMeta(incident.verificationStatus).label}
                            </span>
                          )}
                        </div>
                      </div>
                    </td>
                    <td className="py-3 px-4">
                      <div className="font-bold text-white">{incident.species}</div>
                      <div className="text-slate-400 text-[11px]">{incident.incidentType}</div>
                    </td>
                    <td className="py-3 px-4">
                      <div className="font-semibold text-slate-200">{incident.village}</div>
                      <div className="text-slate-400 text-[11px]">{incident.forestRange}</div>
                    </td>
                    <td className="py-3 px-4 font-mono tabular-nums text-[11px] text-slate-400 whitespace-nowrap">
                      {formatCoordinates(incident.latitude, incident.longitude)}
                    </td>
                    <td className="py-3 px-4">
                      {incident.humanInjury !== 'None' && (
                        <div className="text-red-400 font-semibold flex items-center gap-1">
                          <AlertCircle className="w-3 h-3" /> Injury: {incident.humanInjury}
                        </div>
                      )}
                      {incident.cropDamageEstimatedAcres > 0 && (
                        <div className="text-amber-400 font-mono tabular-nums">
                          Crop: {incident.cropDamageEstimatedAcres} ac
                        </div>
                      )}
                      {incident.livestockLossCount > 0 && (
                        <div className="text-purple-300 font-semibold">
                          Cattle: {incident.livestockLossCount} lost
                        </div>
                      )}
                      {incident.humanInjury === 'None' &&
                        incident.cropDamageEstimatedAcres === 0 &&
                        incident.livestockLossCount === 0 && (
                          <span className="text-slate-500">None reported</span>
                        )}
                    </td>
                    <td className="py-3 px-4">
                      <span
                        className={`inline-block px-2 py-0.5 rounded text-[10px] font-bold ${
                          incident.severity === 'Critical'
                            ? 'bg-red-950 text-red-300 border border-red-800/60'
                            : incident.severity === 'High'
                            ? 'bg-amber-950 text-amber-300 border border-amber-800/60'
                            : incident.severity === 'Moderate'
                            ? 'bg-yellow-950 text-yellow-300 border border-yellow-800/60'
                            : 'bg-emerald-950 text-emerald-300 border border-emerald-800/60'
                        }`}
                      >
                        {incident.severity}
                      </span>
                    </td>
                    <td className="py-3 px-4">
                      <span className="inline-block px-2 py-0.5 rounded text-[10px] font-semibold bg-slate-800 text-slate-200 border border-slate-700">
                        {incident.status}
                      </span>
                    </td>
                    <td className="py-3 px-4 text-right">
                      <div className="inline-flex items-center justify-end gap-1.5">
                        <button
                          type="button"
                          onClick={() => {
                            setDocketError(null);
                            setConfirmDeleteId(null);
                            setViewIncident(incident);
                          }}
                          className="bg-emerald-950 hover:bg-emerald-900 text-emerald-300 font-semibold px-2.5 py-1 rounded border border-emerald-800/60 transition"
                        >
                          View Details
                        </button>
                        {onUpdateIncident && (
                          <button
                            type="button"
                            onClick={() => openEditModal(incident)}
                            aria-label={`Edit incident ${incident.incidentCode}`}
                            className="bg-slate-800 hover:bg-slate-700 text-slate-200 font-semibold px-2.5 py-1 rounded border border-slate-700 transition inline-flex items-center gap-1"
                          >
                            <Pencil className="w-3 h-3" />
                            <span>Edit</span>
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* MODAL 1: CREATE OR EDIT INCIDENT FORM */}
      {isModalOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="incident-form-modal-title"
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-xs overflow-y-auto"
        >
          <div className="bg-slate-900 rounded-2xl shadow-2xl border border-slate-800 w-full max-w-2xl my-8 overflow-hidden animate-in fade-in zoom-in-95">
            {/* Modal Header */}
            <div className="bg-slate-950 border-b border-slate-800 text-white px-6 py-4 flex items-center justify-between">
              <div>
                <span className="text-emerald-400 font-mono text-xs uppercase font-bold tracking-wider">
                  {editingIncident
                    ? `Edit Docket • ${editingIncident.incidentCode}`
                    : 'Field Logging Desk • Form WICPS-1A'}
                </span>
                <h3 id="incident-form-modal-title" className="text-lg font-bold">
                  {editingIncident
                    ? 'Edit Human-Wildlife Incident'
                    : 'Record Human-Wildlife Incident'}
                </h3>
              </div>
              <button
                type="button"
                onClick={handleCloseModal}
                aria-label="Close incident form"
                className="text-slate-400 hover:text-white p-1 rounded-md transition"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* Modal Form */}
            <form
              onSubmit={handleSubmit}
              noValidate
              className="p-6 space-y-4 text-xs text-slate-300 max-h-[80vh] overflow-y-auto"
            >
              {formError && (
                <div
                  role="alert"
                  className="bg-red-950/80 border border-red-700/70 text-red-200 px-3.5 py-2.5 rounded-lg flex items-center gap-2 text-xs font-semibold"
                >
                  <AlertCircle className="w-4 h-4 text-red-400 shrink-0" />
                  <span>{formError}</span>
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                {/* Species */}
                <div>
                  <label htmlFor="incident-species-select" className="block font-bold text-slate-200 mb-1">
                    Wildlife Species *
                  </label>
                  <select
                    id="incident-species-select"
                    value={formData.species}
                    onChange={(e) =>
                      setFormData({ ...formData, species: e.target.value as SpeciesType | '' })
                    }
                    className={`w-full bg-slate-950 border rounded-lg p-2 font-medium text-slate-100 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.species ? 'border-red-500' : 'border-slate-700'
                    }`}
                  >
                    <option value="">Select wildlife species...</option>
                    <option value="Asian Elephant">Asian Elephant</option>
                    <option value="Bengal Tiger">Bengal Tiger</option>
                    <option value="Indian Leopard">Indian Leopard</option>
                    <option value="Sloth Bear">Sloth Bear</option>
                    <option value="Wild Boar">Wild Boar</option>
                    <option value="Gaur">Gaur</option>
                  </select>
                  {formErrors.species && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.species}
                    </span>
                  )}
                </div>

                {/* Incident Type */}
                <div>
                  <label htmlFor="incident-type-select" className="block font-bold text-slate-200 mb-1">
                    Incident Classification *
                  </label>
                  <select
                    id="incident-type-select"
                    value={formData.incidentType}
                    onChange={(e) =>
                      setFormData({ ...formData, incidentType: e.target.value as IncidentType | '' })
                    }
                    className={`w-full bg-slate-950 border rounded-lg p-2 font-medium text-slate-100 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.incidentType ? 'border-red-500' : 'border-slate-700'
                    }`}
                  >
                    <option value="">Select incident classification...</option>
                    <option value="Crop Depredation">Crop Depredation</option>
                    <option value="Human Injury / Attack">Human Injury / Attack</option>
                    <option value="Livestock Predation">Livestock Predation</option>
                    <option value="Property / House Damage">Property / House Damage</option>
                    <option value="Village Incursion">Village Incursion</option>
                    <option value="Infrastructure Breach">Infrastructure Breach</option>
                  </select>
                  {formErrors.incidentType && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.incidentType}
                    </span>
                  )}
                </div>

                {/* Date and Time */}
                <div>
                  <label htmlFor="incident-datetime-input" className="block font-bold text-slate-200 mb-1">
                    Date & Time of Occurrence *
                  </label>
                  <input
                    id="incident-datetime-input"
                    type="datetime-local"
                    value={formData.dateTime}
                    onChange={(e) => setFormData({ ...formData, dateTime: e.target.value })}
                    className={`w-full bg-slate-950 border rounded-lg p-2 font-mono text-slate-100 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.dateTime ? 'border-red-500' : 'border-slate-700'
                    }`}
                    required
                  />
                  {formErrors.dateTime && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.dateTime}
                    </span>
                  )}
                </div>

                {/* Severity */}
                <div>
                  <label htmlFor="incident-severity-select" className="block font-bold text-slate-200 mb-1">
                    Assessed Severity Level *
                  </label>
                  <select
                    id="incident-severity-select"
                    value={formData.severity}
                    onChange={(e) =>
                      setFormData({
                        ...formData,
                        severity: e.target.value as IncidentSeverity | '',
                      })
                    }
                    className={`w-full bg-slate-950 border rounded-lg p-2 font-medium text-slate-100 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.severity ? 'border-red-500' : 'border-slate-700'
                    }`}
                  >
                    <option value="">Select severity level...</option>
                    <option value="Critical">Critical (Immediate QRT Threat)</option>
                    <option value="High">High (High Damage / Nearby)</option>
                    <option value="Moderate">Moderate (Crop Loss / Perimeter)</option>
                    <option value="Low">Low (Buffer sighting / browse)</option>
                  </select>
                  {formErrors.severity && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.severity}
                    </span>
                  )}
                </div>

                {/* Village */}
                <div>
                  <label htmlFor="incident-village-input" className="block font-bold text-slate-200 mb-1">
                    Affected Village / Settlement *
                  </label>
                  <input
                    id="incident-village-input"
                    type="text"
                    placeholder="e.g. Kadambur Fringe, Mangala"
                    value={formData.village}
                    onChange={(e) => setFormData({ ...formData, village: e.target.value })}
                    className={`w-full bg-slate-950 border rounded-lg p-2 text-slate-100 placeholder-slate-500 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.village ? 'border-red-500 bg-red-950/30' : 'border-slate-700'
                    }`}
                  />
                  {formErrors.village && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.village}
                    </span>
                  )}
                </div>

                {/* Forest Range */}
                <div>
                  <label htmlFor="incident-range-select" className="block font-bold text-slate-200 mb-1">
                    Forest Range & Beat *
                  </label>
                  <select
                    id="incident-range-select"
                    value={formData.forestRange}
                    onChange={(e) => setFormData({ ...formData, forestRange: e.target.value })}
                    className={`w-full bg-slate-950 border rounded-lg p-2 font-medium text-slate-100 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.forestRange ? 'border-red-500' : 'border-slate-700'
                    }`}
                  >
                    <option value="">Select forest range...</option>
                    <option value="Hediyala Range (Beat 4)">Hediyala Range (Beat 4)</option>
                    <option value="Gundlupet Buffer">Gundlupet Buffer</option>
                    <option value="Omkar Range">Omkar Range</option>
                    <option value="Maddur Range">Maddur Range</option>
                    <option value="GS Betta Range">GS Betta Range</option>
                  </select>
                  {formErrors.forestRange && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.forestRange}
                    </span>
                  )}
                </div>

                {/* District / Division */}
                <div className="sm:col-span-2">
                  <label htmlFor="incident-district-input" className="block font-bold text-slate-200 mb-1">
                    District / Wildlife Division *
                  </label>
                  <input
                    id="incident-district-input"
                    type="text"
                    list="incident-division-suggestions"
                    placeholder="e.g. Bandipur Division"
                    value={formData.district}
                    onChange={(e) => setFormData({ ...formData, district: e.target.value })}
                    className={`w-full bg-slate-950 border rounded-lg p-2 text-slate-100 placeholder-slate-500 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.district ? 'border-red-500' : 'border-slate-700'
                    }`}
                  />
                  <datalist id="incident-division-suggestions">
                    {DIVISION_OPTIONS.map((opt) => (
                      <option key={opt.id} value={opt.id} />
                    ))}
                  </datalist>
                  {formErrors.district && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.district}
                    </span>
                  )}
                </div>

                {/* Latitude & Longitude */}
                <div>
                  <label htmlFor="incident-lat-input" className="block font-bold text-slate-200 mb-1">
                    Latitude (WGS84) *
                  </label>
                  <input
                    id="incident-lat-input"
                    type="number"
                    step="0.0001"
                    placeholder="e.g. 11.6640"
                    value={formData.latitude}
                    onChange={(e) => setFormData({ ...formData, latitude: e.target.value })}
                    className={`w-full bg-slate-950 border rounded-lg p-2 font-mono text-slate-100 placeholder-slate-500 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.latitude ? 'border-red-500' : 'border-slate-700'
                    }`}
                  />
                  {formErrors.latitude && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.latitude}
                    </span>
                  )}
                </div>

                <div>
                  <label htmlFor="incident-lng-input" className="block font-bold text-slate-200 mb-1">
                    Longitude (WGS84) *
                  </label>
                  <input
                    id="incident-lng-input"
                    type="number"
                    step="0.0001"
                    placeholder="e.g. 76.6220"
                    value={formData.longitude}
                    onChange={(e) => setFormData({ ...formData, longitude: e.target.value })}
                    className={`w-full bg-slate-950 border rounded-lg p-2 font-mono text-slate-100 placeholder-slate-500 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.longitude ? 'border-red-500' : 'border-slate-700'
                    }`}
                  />
                  {formErrors.longitude && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.longitude}
                    </span>
                  )}
                </div>

                {/* Human Injury */}
                <div>
                  <label htmlFor="incident-injury-select" className="block font-bold text-slate-200 mb-1">
                    Human Injury Status *
                  </label>
                  <select
                    id="incident-injury-select"
                    value={formData.humanInjury}
                    onChange={(e) =>
                      setFormData({
                        ...formData,
                        humanInjury: e.target.value as Incident['humanInjury'] | '',
                      })
                    }
                    className={`w-full bg-slate-950 border rounded-lg p-2 font-medium text-slate-100 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.humanInjury ? 'border-red-500' : 'border-slate-700'
                    }`}
                  >
                    <option value="">Select human injury status...</option>
                    <option value="None">None</option>
                    <option value="Minor">Minor (First aid administered)</option>
                    <option value="Severe">Severe (Hospitalization required)</option>
                    <option value="Fatal">Fatal</option>
                  </select>
                  {formErrors.humanInjury && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.humanInjury}
                    </span>
                  )}
                </div>

                {/* Crop Damage */}
                <div>
                  <label htmlFor="incident-crop-input" className="block font-bold text-slate-200 mb-1">
                    Estimated Crop Loss (Acres)
                  </label>
                  <input
                    id="incident-crop-input"
                    type="number"
                    step="0.1"
                    min="0"
                    placeholder="e.g. 2.5"
                    value={formData.cropDamageEstimatedAcres}
                    onChange={(e) =>
                      setFormData({
                        ...formData,
                        cropDamageEstimatedAcres: e.target.value,
                      })
                    }
                    className={`w-full bg-slate-950 border rounded-lg p-2 font-mono text-slate-100 placeholder-slate-500 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.cropDamageEstimatedAcres ? 'border-red-500' : 'border-slate-700'
                    }`}
                  />
                  {formErrors.cropDamageEstimatedAcres && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.cropDamageEstimatedAcres}
                    </span>
                  )}
                </div>

                {/* Human Injuries Count (Optional) */}
                <div>
                  <label htmlFor="incident-injuries-count-input" className="block font-bold text-slate-200 mb-1">
                    Human Injuries Count (Optional)
                  </label>
                  <input
                    id="incident-injuries-count-input"
                    type="number"
                    min="0"
                    max="1000"
                    step="1"
                    placeholder="e.g. 0"
                    value={formData.humanInjuriesCount}
                    onChange={(e) =>
                      setFormData({
                        ...formData,
                        humanInjuriesCount: e.target.value,
                      })
                    }
                    className={`w-full bg-slate-950 border rounded-lg p-2 font-mono text-slate-100 placeholder-slate-500 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.humanInjuriesCount ? 'border-red-500' : 'border-slate-700'
                    }`}
                  />
                  {formErrors.humanInjuriesCount && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.humanInjuriesCount}
                    </span>
                  )}
                </div>

                {/* Livestock Loss Count (Optional) */}
                <div>
                  <label htmlFor="incident-livestock-count-input" className="block font-bold text-slate-200 mb-1">
                    Livestock Loss Count (Optional)
                  </label>
                  <input
                    id="incident-livestock-count-input"
                    type="number"
                    min="0"
                    max="10000"
                    step="1"
                    placeholder="e.g. 0"
                    value={formData.livestockLossCount}
                    onChange={(e) =>
                      setFormData({
                        ...formData,
                        livestockLossCount: e.target.value,
                      })
                    }
                    className={`w-full bg-slate-950 border rounded-lg p-2 font-mono text-slate-100 placeholder-slate-500 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.livestockLossCount ? 'border-red-500' : 'border-slate-700'
                    }`}
                  />
                  {formErrors.livestockLossCount && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.livestockLossCount}
                    </span>
                  )}
                </div>
              </div>

              {/* Description */}
              <div>
                <label htmlFor="incident-description-textarea" className="block font-bold text-slate-200 mb-1">
                  Incident Narrative / Observation Details *
                </label>
                <textarea
                  id="incident-description-textarea"
                  rows={3}
                  placeholder="Provide precise details: herd dynamics, breach point, actions taken by villagers or range guards..."
                  value={formData.description}
                  onChange={(e) => setFormData({ ...formData, description: e.target.value })}
                  className={`w-full bg-slate-950 border rounded-lg p-2.5 text-slate-100 placeholder-slate-500 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                    formErrors.description ? 'border-red-500 bg-red-950/30' : 'border-slate-700'
                  }`}
                />
                {formErrors.description && (
                  <span className="text-red-400 text-[11px] mt-0.5 block">
                    {formErrors.description}
                  </span>
                )}
              </div>

              {/* Image Upload / URL */}
              <div>
                <label htmlFor="incident-image-input" className="block font-bold text-slate-200 mb-1 flex items-center justify-between">
                  <span>Field Photo / Camera Evidence URL</span>
                  <span className="text-[10px] font-normal text-slate-400">
                    Optional link
                  </span>
                </label>
                <div className="flex items-center gap-2">
                  <div className="p-2 bg-slate-950 rounded border border-slate-700 text-slate-400">
                    <Camera className="w-4 h-4" />
                  </div>
                  <input
                    id="incident-image-input"
                    type="url"
                    placeholder="https://... (optional)"
                    value={formData.imageUrl}
                    onChange={(e) => setFormData({ ...formData, imageUrl: e.target.value })}
                    className="w-full bg-slate-950 border border-slate-700 rounded-lg p-2 text-xs text-slate-100 placeholder-slate-500 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden"
                  />
                </div>
              </div>

              {/* Status, Reported By, and Officer */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 pt-2 border-t border-slate-800">
                <div>
                  <label htmlFor="incident-status-select" className="block font-bold text-slate-200 mb-1">
                    Initial Status *
                  </label>
                  <select
                    id="incident-status-select"
                    value={formData.status}
                    onChange={(e) =>
                      setFormData({ ...formData, status: e.target.value as IncidentStatus | '' })
                    }
                    className={`w-full bg-slate-950 border rounded-lg p-2 font-medium text-slate-100 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.status ? 'border-red-500' : 'border-slate-700'
                    }`}
                  >
                    <option value="">Select initial status...</option>
                    <option value="Reported">Reported</option>
                    <option value="Verified">Verified</option>
                    <option value="Patrol Dispatched">Patrol Dispatched</option>
                    <option value="Under Control">Under Control</option>
                    <option value="Resolved">Resolved</option>
                  </select>
                  {formErrors.status && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.status}
                    </span>
                  )}
                </div>

                <div>
                  <label htmlFor="incident-reported-by-input" className="block font-bold text-slate-200 mb-1">
                    Reported By *
                  </label>
                  <input
                    id="incident-reported-by-input"
                    type="text"
                    placeholder="e.g. Village Forest Committee"
                    value={formData.reportedBy}
                    onChange={(e) => setFormData({ ...formData, reportedBy: e.target.value })}
                    className={`w-full bg-slate-950 border rounded-lg p-2 text-slate-100 placeholder-slate-500 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden ${
                      formErrors.reportedBy ? 'border-red-500' : 'border-slate-700'
                    }`}
                  />
                  {formErrors.reportedBy && (
                    <span className="text-red-400 text-[11px] mt-0.5 block">
                      {formErrors.reportedBy}
                    </span>
                  )}
                </div>

                <div>
                  <label htmlFor="incident-officer-input" className="block font-bold text-slate-200 mb-1">
                    Assigned Field Officer
                  </label>
                  <input
                    id="incident-officer-input"
                    type="text"
                    placeholder="e.g. RFO Suresh Kumar (optional)"
                    value={formData.assignedOfficer}
                    onChange={(e) => setFormData({ ...formData, assignedOfficer: e.target.value })}
                    className="w-full bg-slate-950 border border-slate-700 rounded-lg p-2 text-slate-100 placeholder-slate-500 focus:ring-1 focus:ring-emerald-500 focus:outline-hidden"
                  />
                </div>
              </div>

              {/* Form Buttons */}
              <div className="pt-4 flex items-center justify-end gap-3 border-t border-slate-800">
                <button
                  type="button"
                  onClick={handleCloseModal}
                  className="px-4 py-2 border border-slate-700 rounded-lg font-semibold text-slate-300 hover:bg-slate-800 transition"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={isSubmitting}
                  className="px-5 py-2 bg-emerald-600 hover:bg-emerald-500 text-white rounded-lg font-bold shadow-sm transition flex items-center gap-2 disabled:opacity-60"
                >
                  {isSubmitting
                    ? editingIncident
                      ? 'Saving Changes...'
                      : 'Registering...'
                    : editingIncident
                    ? 'Save Incident Changes'
                    : 'Submit Incident Record'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* MODAL 2: VIEW / UPDATE INCIDENT DETAIL */}
      {viewIncident && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-xs">
          <div className="bg-slate-900 rounded-2xl shadow-2xl border border-slate-800 w-full max-w-xl overflow-hidden animate-in fade-in">
            <div className="bg-slate-950 border-b border-slate-800 text-white px-6 py-4 flex items-center justify-between">
              <div>
                <span className="text-emerald-400 font-mono text-xs uppercase font-bold tracking-wider">
                  Incident Docket • {viewIncident.incidentCode}
                </span>
                <h3 className="text-lg font-bold">{viewIncident.species} Conflict</h3>
              </div>
              <button
                onClick={() => setViewIncident(null)}
                className="text-slate-400 hover:text-white p-1 rounded-md transition"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-6 space-y-4 text-xs text-slate-300">
              {viewIncident.imageUrl && (
                <div className="rounded-xl overflow-hidden border border-slate-800">
                  <img
                    src={viewIncident.imageUrl}
                    alt={viewIncident.species}
                    className="w-full h-44 object-cover"
                  />
                </div>
              )}

              <div className="grid grid-cols-2 gap-3 bg-slate-950 p-3 rounded-xl border border-slate-800">
                <div>
                  <span className="text-slate-400 text-[10px] uppercase font-bold">
                    Village & Range
                  </span>
                  <div className="font-bold text-white">{viewIncident.village}</div>
                  <div className="text-slate-400">{viewIncident.forestRange}</div>
                </div>
                <div>
                  <span className="text-slate-400 text-[10px] uppercase font-bold">
                    Coordinates
                  </span>
                  <div className="font-mono font-semibold text-slate-200">
                    {formatCoordinates(viewIncident.latitude, viewIncident.longitude)}
                  </div>
                </div>
                <div>
                  <span className="text-slate-400 text-[10px] uppercase font-bold">
                    Reported By & Officer
                  </span>
                  <div className="font-semibold text-slate-200">{viewIncident.reportedBy}</div>
                  {viewIncident.assignedOfficer && (
                    <div className="text-emerald-300 text-[11px]">{viewIncident.assignedOfficer}</div>
                  )}
                </div>
                <div>
                  <span className="text-slate-400 text-[10px] uppercase font-bold">
                    Impact & Current Status
                  </span>
                  <div className="font-bold text-emerald-400">{viewIncident.status}</div>
                  <div className="text-slate-400 text-[11px] font-mono">
                    Injuries: {viewIncident.humanInjuriesCount} • Livestock: {viewIncident.livestockLossCount} • Crop: {viewIncident.cropDamageEstimatedAcres} ac
                  </div>
                </div>
              </div>

              <div>
                <span className="text-slate-400 text-[10px] uppercase font-bold">Description</span>
                <p className="bg-slate-950 p-3 rounded-lg border border-slate-800 text-slate-200 mt-1 leading-relaxed">
                  {viewIncident.description}
                </p>
              </div>

              {/* Status Update Quick Buttons */}
              <div className="pt-2 border-t border-slate-800">
                <span className="text-slate-400 font-bold block mb-2">Change Status:</span>
                {docketError && (
                  <div
                    role="alert"
                    className="mb-2.5 bg-red-950/80 border border-red-700/70 text-red-200 px-3 py-2 rounded-lg text-[11px] font-semibold flex items-center gap-2"
                  >
                    <AlertCircle className="w-3.5 h-3.5 text-red-400 shrink-0" />
                    <span>{docketError}</span>
                  </div>
                )}
                <div className="flex flex-wrap gap-2">
                  {(
                    [
                      'Reported',
                      'Verified',
                      'Patrol Dispatched',
                      'Under Control',
                      'Resolved',
                      'Closed',
                    ] as IncidentStatus[]
                  ).map((status) => (
                    <button
                      key={status}
                      disabled={isUpdatingStatus}
                      onClick={async () => {
                        setIsUpdatingStatus(true);
                        setDocketError(null);
                        try {
                          await onUpdateStatus(viewIncident.id, status);
                          setViewIncident({ ...viewIncident, status });
                        } catch (err) {
                          setDocketError(
                            err instanceof Error
                              ? err.message
                              : 'Failed to update incident status.'
                          );
                        } finally {
                          setIsUpdatingStatus(false);
                        }
                      }}
                      className={`px-2.5 py-1 rounded text-[11px] font-semibold border transition ${
                        viewIncident.status === status
                          ? 'bg-emerald-600 text-white border-emerald-500'
                          : 'bg-slate-950 text-slate-300 border-slate-700 hover:bg-slate-800'
                      }`}
                    >
                      {status}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="px-6 py-3 bg-slate-950 border-t border-slate-800 flex flex-wrap items-center justify-between gap-2">
              {onDeleteIncident ? (
                confirmDeleteId === viewIncident.id ? (
                  <div className="flex items-center gap-2">
                    <span className="text-[11px] text-red-300 font-semibold">
                      Delete from database?
                    </span>
                    <button
                      type="button"
                      disabled={isUpdatingStatus}
                      onClick={async () => {
                        setIsUpdatingStatus(true);
                        setDocketError(null);
                        try {
                          await onDeleteIncident(viewIncident.id);
                          setConfirmDeleteId(null);
                          setViewIncident(null);
                          setActionFeedback({
                            type: 'success',
                            message: `Incident ${viewIncident.incidentCode} deleted from database.`,
                          });
                        } catch (err) {
                          setDocketError(
                            err instanceof Error ? err.message : 'Failed to delete incident.'
                          );
                        } finally {
                          setIsUpdatingStatus(false);
                        }
                      }}
                      className="px-2.5 py-1 bg-red-600 hover:bg-red-500 text-white font-semibold rounded text-[11px]"
                    >
                      Confirm Delete
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmDeleteId(null)}
                      className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded text-[11px]"
                    >
                      Cancel
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirmDeleteId(viewIncident.id)}
                    className="px-3 py-1.5 bg-red-950/70 hover:bg-red-900/70 border border-red-800/60 text-red-300 font-semibold rounded-lg text-xs transition"
                  >
                    Delete Record
                  </button>
                )
              ) : (
                <span />
              )}

              <div className="flex items-center gap-2">
                {onUpdateIncident && (
                  <button
                    type="button"
                    onClick={() => openEditModal(viewIncident)}
                    className="px-3.5 py-1.5 bg-emerald-600 hover:bg-emerald-500 text-white font-semibold rounded-lg text-xs transition inline-flex items-center gap-1.5"
                  >
                    <Pencil className="w-3.5 h-3.5" />
                    <span>Edit Record</span>
                  </button>
                )}
                <button
                  onClick={() => setViewIncident(null)}
                  className="px-4 py-1.5 bg-slate-800 hover:bg-slate-700 text-white font-semibold rounded-lg text-xs transition"
                >
                  Close Docket
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
