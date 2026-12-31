import {
  AlertDeliveryAttemptRecord,
  AlertDeliveryRecord,
  AlertDetailBundle,
  AlertGenerateResult,
  AlertLifecycleStatus,
  AlertNotification,
  AlertNotificationChannel,
  AlertNotifyResult,
  AlertRuleCreateInput,
  AlertRuleRecord,
  AlertSummary,
  AnimalDetectionRecord,
  InAppNotification,
  NightWatchDashboard,
  NightWatchEscalationEvent,
  NightWatchEscalationPolicy,
  NightWatchEscalationSweepResult,
  NightWatchEventSummary,
  NightWatchNotificationStatus,
  NightWatchRetrySweepResult,
  NightWatchSchedule,
  NightWatchStatus,
  NightWatchZoneConfig,
  NotificationChannelStatus,
  AlertRetrySweepResult,
  AvailableCctvCamera,
  CaptureBaselineResult,
  EvidenceRetentionCleanupResult,
  ObjectDetectorCatalogItem,
  OfficeNotificationChannelStatus,
  OfficeSecurityAlertItem,
  OfficeSecurityCamera,
  OfficeSecurityCameraInput,
  OfficeSecurityConnectionTestResult,
  OfficeSecurityDashboard,
  OfficeSecurityEventDetail,
  OfficeSecurityEventSummary,
  OfficeSecurityEvidenceItem,
  OfficeSecurityModuleStatus,
  OfficeSecurityMonitoringActionResult,
  OfficeSecurityObjectConfig,
  OfficeSecurityObjectConfigInput,
  OfficeSecurityOverrideMode,
  OfficeSecurityReviewAction,
  OfficeSecuritySchedule,
  OfficeSecurityScheduleInput,
  OfficeSecuritySettings,
  OfficeSecurityWorkerHealth,
  OfficeSecurityZone,
  OfficeSecurityZoneInput,
  AnimalHistoryClearResult,
  AnimalHistoryDeleteResult,
  AnimalIdentityDeleteResult,
  AnimalIdentityDetail,
  AnimalIdentitySummary,
  AnimalMergeResult,
  AnimalSighting,
  DevSampleIngestResult,
  ForestOfficerRecord,
  Incident,
  IotEventRecord,
  PatrolOperation,
  ReidMatchDeleteResult,
  ReidMatchRecord,
  RiskZone,
  RtspTestPullInput,
  RtspTestPullResult,
  SpeciesType,
  TelemetryCollar,
  ThermalCamera,
  ThermalCameraCreateInput,
  ThermalCameraCreateResult,
  ThermalFrameRecord,
  UserStaff,
  VillageRiskProfile,
  PredictionResult,
  VideoDetectionEventListResult,
  VideoDetectionJob,
  VideoDetectionJobListResult,
  VideoDetectionStatus,
  VideoJobCancelResult,
  CctvCameraCreateInput,
  CctvCameraListResult,
  CctvCameraRecord,
  CctvCameraUpdateInput,
  TaxonReferenceItem,
  CctvConnectionTestResult,
  CctvDetectionEventListResult,
  CctvWorkerHealth,
  ConflictForecast,
  ConflictRiskCategory,
  ForecastHorizonHours,
  IndividualAnimalMovement,
  MovementObservation,
  MovementObservationsPage,
  PatrolRecommendation,
  PatrolRecommendationActionResult,
  PatrolRecommendationsPage,
  PredictedConflictRiskZone,
  PredictedRiskZoneDetail,
  DataReadinessSummary,
  ForecastDataMode,
  ForecastDataReadinessInfo,
  ImportBatchSummary,
  ImportCommitResult,
  ImportDatasetType,
  ImportPreviewResult,
  ImportRollbackResult,
  ImportRowPreview,
  ReadinessStatus,
  VerificationAuditLogItem,
  VerificationDecisionResult,
  VerificationQueueItem,
  VerificationStatus,
} from '../types';
import {
  ApiVideoDetectionEventDto,
  ApiVideoDetectionJobDto,
  ApiVideoDetectionStatusDto,
  ApiVideoJobCancelDto,
  mapVideoEventFromApi,
  mapVideoJobFromApi,
  mapVideoStatusFromApi,
} from '../utils/videoDetectionHelpers';
import {
  ApiCctvCameraDto,
  ApiCctvDetectionEventDto,
  mapCctvCameraFromApi,
  mapCctvEventFromApi,
} from '../utils/cctvHelpers';
import {
  AnimalRegistryFilterState,
  buildAnimalRegistryQueryParams,
} from '../utils/unifiedIdentityHelpers';
import {
  INITIAL_TELEMETRY,
  INITIAL_STAFF,
} from './mockData';
import { generateDemoPrediction, DemoPredictionOptions } from '../utils/conflictCalculations';
import {
  AlertUpsertInput,
  ApiAlertDeliveryAttemptDto,
  ApiAlertDeliveryDto,
  ApiAlertDetailDto,
  ApiAlertDto,
  ApiAlertGenerateDto,
  ApiAlertNotifyDto,
  ApiAlertRuleDto,
  ApiAlertSummaryDto,
  ApiAnimalDetectionDto,
  ApiAnimalIdentityDetailDto,
  ApiAnimalIdentitySummaryDto,
  ApiAnimalMergeResponseDto,
  ApiCameraCreateDto,
  ApiCameraDto,
  ApiDevSampleIngestDto,
  ApiForestOfficerDto,
  ApiGeoJsonFeatureCollectionDto,
  ApiInAppNotificationDto,
  ApiIncidentDto,
  ApiIotEventDto,
  ApiNotificationChannelStatusDto,
  ApiPatrolDto,
  ApiReidMatchDto,
  ApiRiskZoneFeatureDto,
  ApiRtspTestPullDto,
  ApiSightingDto,
  ApiThermalFrameDto,
  ApiVillageDto,
  buildThermalFrameFilterQuery,
  extractApiErrorMessage,
  IncidentUpsertInput,
  mapAlertDeliveryAttemptFromApi,
  mapAlertDeliveryFromApi,
  mapAlertDetailFromApi,
  mapAlertFromApi,
  mapAlertGenerateFromApi,
  mapAlertNotifyFromApi,
  mapAlertRuleFromApi,
  mapAlertRuleToCreatePayload,
  mapAlertSummaryFromApi,
  mapAlertToCreatePayload,
  mapAlertToUpdatePayload,
  mapAnimalDetectionFromApi,
  mapInAppNotificationFromApi,
  mapNotificationChannelStatusFromApi,
  mapAnimalIdentityDetailFromApi,
  mapAnimalIdentitySummaryFromApi,
  mapAnimalMergeResultFromApi,
  mapCameraCreateFromApi,
  mapCameraFromApi,
  mapCameraToCreatePayload,
  mapDevSampleIngestFromApi,
  mapForestOfficerFromApi,
  mapIncidentFromApi,
  mapIncidentToCreatePayload,
  mapIncidentToUpdatePayload,
  mapIotEventFromApi,
  mapPatrolFromApi,
  mapPatrolToCreatePayload,
  mapPatrolToUpdatePayload,
  mapReidMatchFromApi,
  mapRiskZoneFromGeoJson,
  mapRtspTestPullFromApi,
  mapSightingFromApi,
  mapSightingToCreatePayload,
  mapSightingToUpdatePayload,
  mapThermalFrameFromApi,
  mapVillageFromApi,
  PatrolUpsertInput,
  SightingUpsertInput,
  ThermalFrameFilterParams,
} from '../utils/apiMappers';
import {
  clearSavedApiBaseUrl,
  DEFAULT_LOCAL_API_BASE_URL,
  formatApiUnreachableMessage,
  isLocalhostUrl,
  isValidHttpApiUrl,
  normalizeApiBaseUrl,
  readSavedApiBaseUrl,
  resolveActiveApiBaseUrl,
  resolveEnvApiBaseUrl,
  SETTINGS_STORAGE_KEY,
  writeSavedApiBaseUrl,
} from '../utils/apiConfig';
import {
  AuthenticatedUserProfile,
  AuthStatusSummary,
  clearStoredAuthSession,
  emitAuthUnauthorized,
  getStoredAuthToken,
  normalizeWicpsRole,
  setStoredAuthSession,
  UserAccountRecord,
  WicpsRole,
} from '../utils/authStorage';
import {
  AssistantHistoryPayloadItem,
  AssistantMapLocation,
  AssistantSourceRecord,
  AssistantStatus,
} from '../utils/assistantHelpers';
import {
  parseRetryAfterSeconds,
  RATE_LIMIT_USER_MESSAGE,
  RequestCoordinator,
} from '../utils/requestCoordinator';

const STORAGE_KEYS = {
  LEGACY_VILLAGES: 'wicps_villages_v1',
  TELEMETRY: 'wicps_telemetry_v1',
  STAFF: 'wicps_staff_v1',
  SETTINGS: SETTINGS_STORAGE_KEY,
};

export interface SystemSettings {
  divisionName: string;
  stateDepartment: string;
  alertSoundEnabled: boolean;
  autoRefreshIntervalSec: number;
  fastApiBaseUrl: string;
  postGisDbStatus: 'Connected (FastAPI + PostGIS)' | 'FastAPI Backend Offline';
  telemetrySource: 'Satellite + LoRaWAN Grid (Simulated)' | 'Schema Foundation (Protected)';
  minConflictThreshold: number;
  emergencyDispatchRadiusKm: number;
}

export interface ApiHealthSummary {
  status: string;
  service: string;
  version: string;
  environment: string;
  telemetry_coords_exposed: boolean;
}

export interface DatabaseHealthSummary {
  status: string;
  connected: boolean;
  dialect: string;
  postgis_enabled: boolean;
  postgis_version: string | null;
  counts: Record<string, number>;
}

export class ApiBridgeError extends Error {
  status: number;
  retryAfterSeconds: number | null;

  constructor(message: string, status: number = 0, retryAfterSeconds: number | null = null) {
    super(message);
    this.name = 'ApiBridgeError';
    this.status = status;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

const apiRequestCoordinator = new RequestCoordinator({
  defaultTtlMs: 15_000,
  maxCacheEntries: 250,
});

let manualRefreshDepth = 0;

export function isApiRateLimited(): boolean {
  return apiRequestCoordinator.isRateLimited();
}

export function getApiRateLimitCooldownMs(): number {
  return apiRequestCoordinator.getRemainingCooldownMs();
}

export function recordApiRateLimit(retryAfterSeconds?: number | null): number {
  return apiRequestCoordinator.recordRateLimit(retryAfterSeconds);
}

export function invalidateApiGetCache(): void {
  apiRequestCoordinator.invalidateAll();
}

export async function runManualRefresh<T>(fn: () => Promise<T>): Promise<T> {
  manualRefreshDepth += 1;
  try {
    return await fn();
  } finally {
    manualRefreshDepth = Math.max(0, manualRefreshDepth - 1);
  }
}

function getCacheTtlForPath(normalizedPath: string): number {
  if (/^\/detections\/videos\/[^/]+\/status(\?|$)/.test(normalizedPath)) {
    return 0;
  }
  if (normalizedPath === '/health' || normalizedPath.startsWith('/health?') || normalizedPath === '/auth/status') {
    return 3_000;
  }
  return 15_000;
}

export function getEnvApiBaseUrl(): string {
  const rawEnv =
    typeof import.meta !== 'undefined' &&
    import.meta.env &&
    typeof import.meta.env.VITE_API_BASE_URL === 'string'
      ? import.meta.env.VITE_API_BASE_URL.trim()
      : '';
  return resolveEnvApiBaseUrl({
    rawEnvUrl: rawEnv,
    pageOrigin: typeof window !== 'undefined' ? window.location?.origin : null,
    pageProtocol: typeof window !== 'undefined' ? window.location?.protocol : null,
  });
}

export function getConfiguredApiBaseUrl(): string {
  return resolveActiveApiBaseUrl({ envUrl: getEnvApiBaseUrl() });
}

const DEFAULT_SETTINGS: SystemSettings = {
  divisionName: 'Bandipur Wildlife Division',
  stateDepartment: 'Forest, Ecology & Environment Department',
  alertSoundEnabled: true,
  autoRefreshIntervalSec: 30,
  fastApiBaseUrl: getEnvApiBaseUrl(),
  postGisDbStatus: 'Connected (FastAPI + PostGIS)',
  telemetrySource: 'Satellite + LoRaWAN Grid (Simulated)',
  minConflictThreshold: 65,
  emergencyDispatchRadiusKm: 5.0,
};

function getFromStorage<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return fallback;
    return JSON.parse(raw);
  } catch {
    return fallback;
  }
}

function saveToStorage<T>(key: string, data: T): void {
  try {
    localStorage.setItem(key, JSON.stringify(data));
  } catch {
    // Ignore storage quota issues for settings
  }
}

interface PaginatedApiResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  baseUrlOverride?: string
): Promise<T> {
  const baseUrl =
    baseUrlOverride !== undefined
      ? normalizeApiBaseUrl(baseUrlOverride, '')
      : getConfiguredApiBaseUrl();

  if (!baseUrl || !isValidHttpApiUrl(baseUrl)) {
    throw new ApiBridgeError(
      `Invalid FastAPI base URL "${baseUrlOverride ?? baseUrl}". Provide a full http:// or https:// URL (e.g. http://localhost:8000/api/v1 or https://your-tunnel.trycloudflare.com/api/v1).`,
      0
    );
  }

  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  const url = `${baseUrl}${normalizedPath}`;
  const method = (options.method || 'GET').toUpperCase();
  const isGetRequest = method === 'GET';
  const isMutationRequest =
    method === 'POST' || method === 'PUT' || method === 'PATCH' || method === 'DELETE';

  const isFormData = typeof FormData !== 'undefined' && options.body instanceof FormData;
  const hasJsonBody = options.body !== undefined && options.body !== null && !isFormData;
  const headers: Record<string, string> = hasJsonBody
    ? {
        'Content-Type': 'application/json',
        ...((options.headers as Record<string, string>) || {}),
      }
    : { ...((options.headers as Record<string, string>) || {}) };
  const token = getStoredAuthToken();
  const hasCameraKey = Boolean(headers['X-Camera-Key'] || headers['x-camera-key']);
  if (token && !headers.Authorization && !headers.authorization && !hasCameraKey) {
    headers.Authorization = `Bearer ${token}`;
  }

  const executeNetworkFetch = async (): Promise<T> => {
    let response: Response;
    try {
      response = await fetch(url, {
        ...options,
        headers,
      });
    } catch (err) {
      const reason = err instanceof Error ? err.message : 'Network error';
      const pageProtocol = typeof window !== 'undefined' ? window.location.protocol : undefined;
      const pageOrigin = typeof window !== 'undefined' ? window.location.origin : undefined;
      throw new ApiBridgeError(
        formatApiUnreachableMessage({
          baseUrl,
          reason,
          pageProtocol,
          pageOrigin,
        }),
        0
      );
    }

    let parsedBody: unknown = null;
    const contentType = response.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      try {
        parsedBody = await response.json();
      } catch {
        parsedBody = null;
      }
    }

    if (!response.ok) {
      if (response.status === 429) {
        const retryHeader = parseRetryAfterSeconds(response.headers.get('retry-after'));
        const waitSeconds = apiRequestCoordinator.recordRateLimit(retryHeader);
        throw new ApiBridgeError(RATE_LIMIT_USER_MESSAGE, 429, waitSeconds);
      }

      if (
        response.status === 401 &&
        !hasCameraKey &&
        !normalizedPath.startsWith('/auth/login') &&
        !normalizedPath.startsWith('/auth/register') &&
        !normalizedPath.startsWith('/auth/forgot-password') &&
        !normalizedPath.startsWith('/auth/reset-password') &&
        !normalizedPath.startsWith('/auth/bootstrap-admin') &&
        !normalizedPath.startsWith('/auth/status')
      ) {
        apiRequestCoordinator.invalidateAll();
        emitAuthUnauthorized();
      }
      const message = extractApiErrorMessage(
        response.status,
        parsedBody,
        response.statusText || 'API request failed'
      );
      if (response.status === 404 && /not found/i.test(message)) {
        const hint = normalizedPath.startsWith('/office-security')
          ? 'Verify the backend container/service is rebuilt with the Office Security router registered under /api/v1 and Alembic migrations are up to date.'
          : 'Verify VITE_API_BASE_URL points to the FastAPI /api/v1 service, the latest backend build is running, and Alembic migrations are up to date.';
        throw new ApiBridgeError(
          `${message} (${method} ${url}). ${hint}`,
          response.status
        );
      }
      throw new ApiBridgeError(message, response.status);
    }

    if (isMutationRequest) {
      apiRequestCoordinator.invalidateAll();
    } else {
      apiRequestCoordinator.recordSuccess();
    }

    return parsedBody as T;
  };

  if (isGetRequest && !options.signal) {
    const forceRefresh = manualRefreshDepth > 0 || options.cache === 'reload';
    const requestKey = `${url}::${token ? 'auth' : 'anon'}::${hasCameraKey ? 'cam' : 'std'}`;
    const ttlMs = getCacheTtlForPath(normalizedPath);
    return apiRequestCoordinator.executeGet<T>(
      requestKey,
      executeNetworkFetch,
      { ttlMs, forceRefresh, allowDuringCooldown: forceRefresh },
      (waitSec) => new ApiBridgeError(RATE_LIMIT_USER_MESSAGE, 429, waitSec)
    );
  }

  return executeNetworkFetch();
}

interface ApiAuthStatusDto {
  authenticated?: boolean;
  user?: ApiAuthenticatedProfileDto | null;
  auth_enabled: boolean;
  password_login_enabled: boolean;
  oidc_enabled: boolean;
  oidc_issuer: string | null;
  needs_initial_setup: boolean;
}

interface ApiAuthenticatedProfileDto {
  id: string | null;
  subject: string;
  email: string | null;
  display_name: string;
  role: string;
  roles: string[];
  effective_roles: string[];
  auth_method: string;
}

interface ApiLoginResponseDto {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: ApiAuthenticatedProfileDto;
}

interface ApiUserAccountDto {
  id: string;
  email: string;
  username: string;
  display_name: string;
  role: string;
  is_active: boolean;
  last_login_at: string | null;
  created_at: string;
  updated_at: string;
}

interface ApiRegisterResponseDto {
  id: string;
  email: string;
  username: string;
  display_name: string;
  role: string;
  is_active: boolean;
  requires_approval: boolean;
  message: string;
}

interface ApiForgotPasswordResponseDto {
  status: string;
  message: string;
}

interface ApiValidateResetTokenResponseDto {
  valid: boolean;
  expires_at?: string | null;
  detail?: string | null;
}

interface ApiResetPasswordResponseDto {
  status: string;
  message: string;
}

interface ApiAnimalDetectionListDto extends PaginatedApiResponse<ApiAnimalDetectionDto> {
  eligible_clear_count?: number;
}

interface ApiAnimalDetectionDeleteDto {
  status: string;
  id: string;
  source_filename: string;
  deleted_at: string;
  deleted_by: string;
  storage_cleaned: boolean;
  storage_preserved_reason?: string | null;
  records_deleted?: number;
  reid_records_deleted?: number;
  storage_objects_cleaned?: number;
  storage_objects_preserved?: number;
  storage_cleanup_failed?: number;
}

interface ApiAnimalDetectionClearDto {
  status: string;
  cleared_count: number;
  skipped_unauthorized_count: number;
  storage_objects_cleaned: number;
  storage_objects_preserved: number;
  storage_cleanup_failed?: number;
  permanent?: boolean;
}

interface ApiAnimalHistoryDeleteDto {
  status: 'deleted';
  animal_id: string;
  animal_code: string;
  history_item_id: string;
  preserved_identity: boolean;
  identity_removed?: boolean;
  remaining_history_count: number;
  updated_reference_image_count: number;
  updated_total_sightings: number;
  storage_objects_cleaned: number;
  storage_objects_preserved: number;
  storage_cleanup_failed: number;
  deleted_at: string;
  deleted_by: string;
}

interface ApiAnimalHistoryClearDto {
  status: 'cleared';
  animal_id: string;
  animal_code: string;
  cleared_count: number;
  skipped_unauthorized_count: number;
  preserved_identity: boolean;
  identity_removed?: boolean;
  remaining_history_count: number;
  updated_reference_image_count: number;
  updated_total_sightings: number;
  storage_objects_cleaned: number;
  storage_objects_preserved: number;
  storage_cleanup_failed: number;
  deleted_at: string;
  deleted_by: string;
}

interface ApiReidMatchDeleteDto {
  status: 'deleted' | 'already_deleted';
  id: string;
  source_type?: string;
  species?: string;
  deleted_source_detection?: boolean;
  records_deleted?: number;
  reid_records_deleted?: number;
  affected_identity_ids?: string[];
  removed_identity_ids?: string[];
  preserved_identity?: boolean;
  identity_removed?: boolean;
  storage_objects_cleaned?: number;
  storage_objects_preserved?: number;
  storage_cleanup_failed?: number;
  storage_preserved_reason?: string | null;
  deleted_at: string;
  deleted_by: string;
}

function mapUserProfileFromApi(dto: ApiAuthenticatedProfileDto): AuthenticatedUserProfile {
  return {
    id: dto.id ?? null,
    subject: dto.subject,
    email: dto.email ?? null,
    displayName: dto.display_name,
    role: normalizeWicpsRole(dto.role),
    roles: dto.roles ?? [],
    effectiveRoles: dto.effective_roles ?? [],
    authMethod: dto.auth_method,
  };
}

function mapUserAccountFromApi(dto: ApiUserAccountDto): UserAccountRecord {
  return {
    id: dto.id,
    email: dto.email,
    username: dto.username,
    displayName: dto.display_name,
    role: normalizeWicpsRole(dto.role),
    isActive: dto.is_active,
    lastLoginAt: dto.last_login_at ?? null,
    createdAt: dto.created_at,
    updatedAt: dto.updated_at,
  };
}

export const apiBridge = {
  getApiBaseUrl(): string {
    return getConfiguredApiBaseUrl();
  },

  getEnvDefaultApiBaseUrl(): string {
    return getEnvApiBaseUrl();
  },

  // --- Authentication & RBAC ---
  async getAuthStatus(baseUrlOverride?: string): Promise<AuthStatusSummary> {
    const dto = await apiRequest<ApiAuthStatusDto>('/auth/status', { method: 'GET' }, baseUrlOverride);
    const mappedUser = dto?.user ? mapUserProfileFromApi(dto.user) : null;
    return {
      authenticated: Boolean(dto?.authenticated && mappedUser),
      user: mappedUser,
      authEnabled: Boolean(dto?.auth_enabled),
      passwordLoginEnabled: Boolean(dto?.password_login_enabled),
      oidcEnabled: Boolean(dto?.oidc_enabled),
      oidcIssuer: dto?.oidc_issuer ?? null,
      needsInitialSetup: Boolean(dto?.needs_initial_setup),
    };
  },

  async bootstrapInitialAdmin(input: {
    email: string;
    displayName: string;
    password: string;
  }): Promise<AuthenticatedUserProfile> {
    const res = await apiRequest<ApiLoginResponseDto>('/auth/bootstrap-admin', {
      method: 'POST',
      body: JSON.stringify({
        email: input.email.trim(),
        display_name: input.displayName.trim(),
        password: input.password,
      }),
    });
    const profile = mapUserProfileFromApi(res.user);
    setStoredAuthSession(res.access_token, profile);
    return profile;
  },

  async login(identifier: string, password: string): Promise<AuthenticatedUserProfile> {
    const res = await apiRequest<ApiLoginResponseDto>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({
        identifier: identifier.trim(),
        password,
      }),
    });
    const profile = mapUserProfileFromApi(res.user);
    setStoredAuthSession(res.access_token, profile);
    return profile;
  },

  async registerAccount(input: {
    fullName: string;
    email: string;
    password: string;
    confirmPassword: string;
  }): Promise<{
    id: string;
    email: string;
    username: string;
    displayName: string;
    role: WicpsRole;
    isActive: boolean;
    requiresApproval: boolean;
    message: string;
  }> {
    const res = await apiRequest<ApiRegisterResponseDto>('/auth/register', {
      method: 'POST',
      body: JSON.stringify({
        full_name: input.fullName.trim(),
        email: input.email.trim(),
        password: input.password,
        confirm_password: input.confirmPassword,
      }),
    });
    return {
      id: res.id,
      email: res.email,
      username: res.username,
      displayName: res.display_name,
      role: normalizeWicpsRole(res.role),
      isActive: Boolean(res.is_active),
      requiresApproval: Boolean(res.requires_approval),
      message: res.message,
    };
  },

  async requestPasswordReset(email: string): Promise<{ status: string; message: string }> {
    const res = await apiRequest<ApiForgotPasswordResponseDto>('/auth/forgot-password', {
      method: 'POST',
      body: JSON.stringify({ email: email.trim() }),
    });
    if (!res || res.status !== 'accepted' || typeof res.message !== 'string') {
      throw new ApiBridgeError(
        'Password reset request was not accepted by the backend email service.',
        502
      );
    }
    return { status: res.status, message: res.message };
  },

  async validatePasswordResetToken(token: string): Promise<{
    valid: boolean;
    expiresAt: string | null;
    detail: string | null;
  }> {
    const res = await apiRequest<ApiValidateResetTokenResponseDto>('/auth/reset-password/validate', {
      method: 'POST',
      body: JSON.stringify({ token: token.trim() }),
    });
    return {
      valid: Boolean(res.valid),
      expiresAt: res.expires_at ?? null,
      detail: res.detail ?? null,
    };
  },

  async resetPassword(input: {
    token: string;
    newPassword: string;
    confirmPassword: string;
  }): Promise<{ status: string; message: string }> {
    const res = await apiRequest<ApiResetPasswordResponseDto>('/auth/reset-password', {
      method: 'POST',
      body: JSON.stringify({
        token: input.token.trim(),
        new_password: input.newPassword,
        confirm_password: input.confirmPassword,
      }),
    });
    return { status: res.status, message: res.message };
  },

  async getCurrentUser(): Promise<AuthenticatedUserProfile> {
    const dto = await apiRequest<ApiAuthenticatedProfileDto>('/auth/me', { method: 'GET' });
    const profile = mapUserProfileFromApi(dto);
    const token = getStoredAuthToken();
    if (token) {
      setStoredAuthSession(token, profile);
    }
    return profile;
  },

  async authenticateWithToken(rawToken: string): Promise<AuthenticatedUserProfile> {
    const clean = rawToken.trim();
    const dto = await apiRequest<ApiAuthenticatedProfileDto>('/auth/me', {
      method: 'GET',
      headers: {
        Authorization: `Bearer ${clean}`,
      },
    });
    const profile = mapUserProfileFromApi(dto);
    setStoredAuthSession(clean, profile);
    return profile;
  },

  logout(): void {
    clearStoredAuthSession();
  },

  async listUsers(): Promise<UserAccountRecord[]> {
    const rows = await apiRequest<ApiUserAccountDto[]>('/auth/users', { method: 'GET' });
    return rows.map(mapUserAccountFromApi);
  },

  async createUser(input: {
    email: string;
    username?: string;
    displayName: string;
    role: WicpsRole;
    password: string;
  }): Promise<UserAccountRecord> {
    const dto = await apiRequest<ApiUserAccountDto>('/auth/users', {
      method: 'POST',
      body: JSON.stringify({
        email: input.email.trim(),
        username: input.username?.trim() || null,
        display_name: input.displayName.trim(),
        role: input.role,
        password: input.password,
      }),
    });
    return mapUserAccountFromApi(dto);
  },

  async updateUser(
    userId: string,
    updates: {
      displayName?: string;
      role?: WicpsRole;
      isActive?: boolean;
      password?: string;
    }
  ): Promise<UserAccountRecord> {
    const payload: Record<string, unknown> = {};
    if (updates.displayName !== undefined) payload.display_name = updates.displayName.trim();
    if (updates.role !== undefined) payload.role = updates.role;
    if (updates.isActive !== undefined) payload.is_active = updates.isActive;
    if (updates.password !== undefined && updates.password) payload.password = updates.password;
    const dto = await apiRequest<ApiUserAccountDto>(`/auth/users/${userId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
    return mapUserAccountFromApi(dto);
  },

  // --- Health & Database Verification ---
  async checkHealth(baseUrlOverride?: string): Promise<ApiHealthSummary> {
    return apiRequest<ApiHealthSummary>('/health', { method: 'GET' }, baseUrlOverride);
  },

  async checkDatabaseHealth(baseUrlOverride?: string): Promise<DatabaseHealthSummary> {
    return apiRequest<DatabaseHealthSummary>(
      '/health/database',
      { method: 'GET' },
      baseUrlOverride
    );
  },

  // --- Incidents (API-backed) ---
  async getIncidents(): Promise<Incident[]> {
    const res = await apiRequest<PaginatedApiResponse<ApiIncidentDto>>(
      '/incidents?page=1&page_size=200'
    );
    return res.items.map(mapIncidentFromApi);
  },

  async createIncident(incidentData: Omit<Incident, 'id' | 'incidentCode'>): Promise<Incident> {
    const payload = mapIncidentToCreatePayload(incidentData);
    const created = await apiRequest<ApiIncidentDto>('/incidents', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    return mapIncidentFromApi(created);
  },

  async updateIncident(
    id: string,
    incidentData: Partial<IncidentUpsertInput>
  ): Promise<Incident> {
    const payload = mapIncidentToUpdatePayload(incidentData);
    const updated = await apiRequest<ApiIncidentDto>(`/incidents/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
    return mapIncidentFromApi(updated);
  },

  async updateIncidentStatus(
    id: string,
    status: Incident['status'],
    assignedOfficer?: string
  ): Promise<Incident> {
    const body: Record<string, unknown> = { status };
    if (assignedOfficer !== undefined) {
      body.assigned_officer = assignedOfficer;
    }
    const updated = await apiRequest<ApiIncidentDto>(`/incidents/${id}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    });
    return mapIncidentFromApi(updated);
  },

  async deleteIncident(id: string): Promise<void> {
    await apiRequest<{ status: string; id: string }>(`/incidents/${id}`, {
      method: 'DELETE',
    });
  },

  // --- Sightings (API-backed) ---
  async getSightings(): Promise<AnimalSighting[]> {
    const res = await apiRequest<PaginatedApiResponse<ApiSightingDto>>(
      '/sightings?page=1&page_size=200'
    );
    return res.items.map(mapSightingFromApi);
  },

  async createSighting(
    sightingData: SightingUpsertInput
  ): Promise<AnimalSighting> {
    const payload = mapSightingToCreatePayload(sightingData);
    const created = await apiRequest<ApiSightingDto>('/sightings', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    return mapSightingFromApi(created);
  },

  async updateSighting(
    id: string,
    sightingData: Partial<SightingUpsertInput>
  ): Promise<AnimalSighting> {
    const payload = mapSightingToUpdatePayload(sightingData);
    const updated = await apiRequest<ApiSightingDto>(`/sightings/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
    return mapSightingFromApi(updated);
  },

  async deleteSighting(id: string): Promise<void> {
    await apiRequest<{ status: string; id: string }>(`/sightings/${id}`, {
      method: 'DELETE',
    });
  },

  // --- Alerts (API-backed) ---
  async getAlerts(): Promise<AlertNotification[]> {
    const res = await apiRequest<PaginatedApiResponse<ApiAlertDto>>(
      '/alerts?page=1&page_size=200'
    );
    return res.items.map(mapAlertFromApi);
  },

  async createAlert(alertData: AlertUpsertInput): Promise<AlertNotification> {
    const payload = mapAlertToCreatePayload(alertData);
    const created = await apiRequest<ApiAlertDto>('/alerts', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    return mapAlertFromApi(created);
  },

  async updateAlert(
    id: string,
    alertData: Partial<AlertUpsertInput>
  ): Promise<AlertNotification> {
    const payload = mapAlertToUpdatePayload(alertData);
    const updated = await apiRequest<ApiAlertDto>(`/alerts/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
    return mapAlertFromApi(updated);
  },

  async deleteAlert(id: string): Promise<void> {
    await apiRequest<{ status: string; id: string }>(`/alerts/${id}`, {
      method: 'DELETE',
    });
  },

  async acknowledgeAlert(id: string, officerName: string): Promise<AlertNotification> {
    const updated = await apiRequest<ApiAlertDto>(`/alerts/${id}`, {
      method: 'PUT',
      body: JSON.stringify({
        acknowledged: true,
        acknowledged_by: officerName,
        acknowledged_at: new Date().toISOString(),
      }),
    });
    return mapAlertFromApi(updated);
  },

  async getAlertSummary(params?: {
    division?: string;
    forestRange?: string;
  }): Promise<AlertSummary> {
    const qs = new URLSearchParams();
    if (params?.division && params.division !== 'All Divisions') {
      qs.set('division', params.division);
    }
    if (params?.forestRange && params.forestRange !== 'All') {
      qs.set('forest_range', params.forestRange);
    }
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    const dto = await apiRequest<ApiAlertSummaryDto>(`/alerts/summary${suffix}`);
    return mapAlertSummaryFromApi(dto);
  },

  async getAlertDetail(id: string): Promise<AlertDetailBundle> {
    const dto = await apiRequest<ApiAlertDetailDto>(`/alerts/${id}/detail`);
    return mapAlertDetailFromApi(dto);
  },

  async generateAlertsFromPrediction(input: {
    horizonHours: 24 | 48 | 72;
    division?: string;
    species?: string;
    minSeverity?: 'High' | 'Critical';
    notifyChannels?: AlertNotificationChannel[];
  }): Promise<AlertGenerateResult> {
    const dto = await apiRequest<ApiAlertGenerateDto>('/alerts/generate-from-prediction', {
      method: 'POST',
      body: JSON.stringify({
        horizon_hours: input.horizonHours,
        division:
          input.division && input.division !== 'All Divisions' ? input.division : null,
        species: input.species && input.species !== 'All' ? input.species : null,
        min_severity: input.minSeverity || 'High',
        notify_channels: input.notifyChannels || ['in_app'],
      }),
    });
    return mapAlertGenerateFromApi(dto);
  },

  async acknowledgeAlertLifecycle(id: string, note?: string): Promise<AlertNotification> {
    const dto = await apiRequest<ApiAlertDto>(`/alerts/${id}/acknowledge`, {
      method: 'POST',
      body: JSON.stringify({ note: note?.trim() || null }),
    });
    return mapAlertFromApi(dto);
  },

  async assignAlertOfficer(
    id: string,
    input: {
      officerId: string;
      note?: string;
      notifyChannels?: AlertNotificationChannel[];
    }
  ): Promise<AlertNotification> {
    const dto = await apiRequest<ApiAlertDto>(`/alerts/${id}/assign`, {
      method: 'POST',
      body: JSON.stringify({
        officer_id: input.officerId,
        note: input.note?.trim() || null,
        notify_channels: input.notifyChannels || ['in_app'],
      }),
    });
    return mapAlertFromApi(dto);
  },

  async transitionAlertLifecycle(
    id: string,
    input: {
      targetStatus: AlertLifecycleStatus;
      note?: string;
      responseStatus?: AlertNotification['responseStatus'];
    }
  ): Promise<AlertNotification> {
    const dto = await apiRequest<ApiAlertDto>(`/alerts/${id}/transition`, {
      method: 'POST',
      body: JSON.stringify({
        target_status: input.targetStatus,
        note: input.note?.trim() || null,
        response_status: input.responseStatus || null,
      }),
    });
    return mapAlertFromApi(dto);
  },

  async dispatchAlertNotifications(
    id: string,
    input: {
      channels: AlertNotificationChannel[];
      officerIds?: string[];
      forceRetryFailed?: boolean;
    }
  ): Promise<AlertNotifyResult> {
    const dto = await apiRequest<ApiAlertNotifyDto>(`/alerts/${id}/notify`, {
      method: 'POST',
      body: JSON.stringify({
        channels: input.channels,
        officer_ids: input.officerIds && input.officerIds.length > 0 ? input.officerIds : null,
        force_retry_failed: Boolean(input.forceRetryFailed),
      }),
    });
    return mapAlertNotifyFromApi(dto);
  },

  async getNotificationChannelStatus(): Promise<NotificationChannelStatus[]> {
    const rows = await apiRequest<ApiNotificationChannelStatusDto[]>(
      '/alerts/notifications/status'
    );
    return rows.map(mapNotificationChannelStatusFromApi);
  },

  async getInAppNotifications(unreadOnly = false): Promise<InAppNotification[]> {
    const rows = await apiRequest<ApiInAppNotificationDto[]>(
      `/alerts/notifications/in-app?unread_only=${unreadOnly ? 'true' : 'false'}`
    );
    return rows.map(mapInAppNotificationFromApi);
  },

  async markInAppNotificationRead(deliveryId: string): Promise<void> {
    await apiRequest(`/alerts/notifications/${deliveryId}/read`, {
      method: 'POST',
    });
  },

  async updateAlertResponse(
    id: string,
    status: AlertNotification['responseStatus'],
    assignedOfficer?: string
  ): Promise<AlertNotification> {
    const payload: Record<string, unknown> = { response_status: status };
    if (assignedOfficer !== undefined) {
      payload.assigned_officer = assignedOfficer.trim() || null;
    }
    const updated = await apiRequest<ApiAlertDto>(`/alerts/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
    return mapAlertFromApi(updated);
  },

  // --- Patrol Operations (API-backed) ---
  async getPatrols(): Promise<PatrolOperation[]> {
    const res = await apiRequest<PaginatedApiResponse<ApiPatrolDto>>(
      '/patrols?page=1&page_size=200'
    );
    return res.items.map(mapPatrolFromApi);
  },

  async updatePatrol(
    id: string,
    patrolData: Partial<PatrolUpsertInput>
  ): Promise<PatrolOperation> {
    const payload = mapPatrolToUpdatePayload(patrolData);
    const updated = await apiRequest<ApiPatrolDto>(`/patrols/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
    return mapPatrolFromApi(updated);
  },

  async updatePatrolStatus(
    id: string,
    status: PatrolOperation['status']
  ): Promise<PatrolOperation> {
    const updated = await apiRequest<ApiPatrolDto>(`/patrols/${id}`, {
      method: 'PUT',
      body: JSON.stringify({ status }),
    });
    return mapPatrolFromApi(updated);
  },

  async createPatrol(
    patrolData: Omit<PatrolOperation, 'id' | 'patrolCode'>
  ): Promise<PatrolOperation> {
    const payload = mapPatrolToCreatePayload(patrolData);
    const created = await apiRequest<ApiPatrolDto>('/patrols', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    return mapPatrolFromApi(created);
  },

  async deletePatrol(id: string): Promise<void> {
    await apiRequest<{ status: string; id: string }>(`/patrols/${id}`, {
      method: 'DELETE',
    });
  },

  // --- Villages & GIS Risk Zones (API-backed) ---
  async getVillages(): Promise<VillageRiskProfile[]> {
    const res = await apiRequest<PaginatedApiResponse<ApiVillageDto>>(
      '/villages?page=1&page_size=200'
    );
    return res.items.map(mapVillageFromApi);
  },

  async getRiskZones(): Promise<RiskZone[]> {
    const fc = await apiRequest<ApiGeoJsonFeatureCollectionDto<ApiRiskZoneFeatureDto>>(
      '/gis/risk-zones'
    );
    return (fc.features ?? []).map(mapRiskZoneFromGeoJson);
  },

  // --- Phase 1: Thermal Cameras & Frame Ingestion ---
  async getCameras(): Promise<ThermalCamera[]> {
    const res = await apiRequest<PaginatedApiResponse<ApiCameraDto>>(
      '/cameras?page=1&page_size=200'
    );
    return res.items.map(mapCameraFromApi);
  },

  async registerCamera(input: ThermalCameraCreateInput): Promise<ThermalCameraCreateResult> {
    const payload = mapCameraToCreatePayload(input);
    const created = await apiRequest<ApiCameraCreateDto>('/cameras', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    return mapCameraCreateFromApi(created);
  },

  async updateCameraStatus(
    cameraId: string,
    status: ThermalCamera['status']
  ): Promise<ThermalCamera> {
    const updated = await apiRequest<ApiCameraDto>(`/cameras/${cameraId}`, {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    });
    return mapCameraFromApi(updated);
  },

  async deleteCamera(cameraId: string): Promise<{
    status: string;
    id: string;
    camera_code?: string;
    preserved_frames?: number;
  }> {
    return apiRequest<{
      status: string;
      id: string;
      camera_code?: string;
      preserved_frames?: number;
    }>(`/cameras/${cameraId}`, {
      method: 'DELETE',
    });
  },

  async getThermalFrames(filters: ThermalFrameFilterParams = {}): Promise<{
    items: ThermalFrameRecord[];
    total: number;
    page: number;
    pageSize: number;
    totalPages: number;
  }> {
    const qs = buildThermalFrameFilterQuery(filters);
    const res = await apiRequest<PaginatedApiResponse<ApiThermalFrameDto>>(
      `/ingest/frames?${qs}`
    );
    return {
      items: res.items.map(mapThermalFrameFromApi),
      total: res.total,
      page: res.page,
      pageSize: res.page_size,
      totalPages: res.total_pages,
    };
  },

  async uploadDevSample(params: {
    file: File;
    cameraId?: string;
    targetFps?: number;
    onProgress?: (percent: number) => void;
  }): Promise<DevSampleIngestResult> {
    const formData = new FormData();
    formData.append('file', params.file);
    if (params.cameraId) {
      formData.append('camera_id', params.cameraId);
    }
    if (params.targetFps !== undefined) {
      formData.append('target_fps', String(params.targetFps));
    }

    if (params.onProgress && typeof XMLHttpRequest !== 'undefined') {
      const baseUrl = getConfiguredApiBaseUrl();
      const url = `${baseUrl}/ingest/dev-sample`;
      const dto = await new Promise<ApiDevSampleIngestDto>((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open('POST', url, true);
        const token = getStoredAuthToken();
        if (token) {
          xhr.setRequestHeader('Authorization', `Bearer ${token}`);
        }
        xhr.upload.onprogress = (evt) => {
          if (evt.lengthComputable && evt.total > 0) {
            params.onProgress?.(Math.min(100, Math.round((evt.loaded / evt.total) * 100)));
          }
        };
        xhr.onload = () => {
          let parsed: unknown = null;
          try {
            parsed = xhr.responseText ? JSON.parse(xhr.responseText) : null;
          } catch {
            parsed = null;
          }
          if (xhr.status >= 200 && xhr.status < 300) {
            resolve(parsed as ApiDevSampleIngestDto);
          } else {
            if (xhr.status === 401) {
              emitAuthUnauthorized();
            }
            const msg = extractApiErrorMessage(
              xhr.status,
              parsed,
              xhr.statusText || 'Thermal upload failed'
            );
            reject(new ApiBridgeError(msg, xhr.status));
          }
        };
        xhr.onerror = () => {
          reject(
            new ApiBridgeError(
              `Network error uploading thermal sample to ${url}.`,
              0
            )
          );
        };
        xhr.send(formData);
      });
      return mapDevSampleIngestFromApi(dto);
    }

    const res = await apiRequest<ApiDevSampleIngestDto>('/ingest/dev-sample', {
      method: 'POST',
      body: formData,
    });
    return mapDevSampleIngestFromApi(res);
  },

  getThermalFrameImageUrl(
    frameId: string,
    variant: 'raw' | 'processed',
    preview: boolean = variant === 'raw'
  ): string {
    const baseUrl = getConfiguredApiBaseUrl();
    const qs = new URLSearchParams({ variant });
    if (preview && variant === 'raw') {
      qs.set('preview', 'true');
    }
    return `${baseUrl}/ingest/frames/${frameId}/image?${qs.toString()}`;
  },

  async testRtspPull(input: RtspTestPullInput): Promise<RtspTestPullResult> {
    const res = await apiRequest<ApiRtspTestPullDto>('/ingest/rtsp/test-pull', {
      method: 'POST',
      body: JSON.stringify({
        camera_id: input.cameraId || null,
        rtsp_url: input.rtspUrl.trim(),
        max_frames: input.maxFrames,
        timeout_seconds: input.timeoutSeconds,
      }),
    });
    return mapRtspTestPullFromApi(res);
  },

  // --- Phase 1 / Phase 2 / Phase 3: Animal Detection, SpeciesNet, Re-ID & Wildlife Intelligence ---
  getAnimalDetectionImageUrl(detectionId: string): string {
    const baseUrl = getConfiguredApiBaseUrl();
    return `${baseUrl}/detections/${detectionId}/image`;
  },

  async getAnimalDetections(params: {
    page?: number;
    pageSize?: number;
    processingStatus?: string;
    search?: string;
  } = {}): Promise<{
    items: AnimalDetectionRecord[];
    total: number;
    page: number;
    pageSize: number;
    totalPages: number;
    eligibleClearCount: number;
  }> {
    const baseUrl = getConfiguredApiBaseUrl();
    const qs = new URLSearchParams();
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 25));
    if (params.processingStatus && params.processingStatus !== 'All') {
      qs.set('processing_status', params.processingStatus);
    }
    if (params.search && params.search.trim()) {
      qs.set('search', params.search.trim());
    }
    const res = await apiRequest<ApiAnimalDetectionListDto>(
      `/detections?${qs.toString()}`
    );
    return {
      items: res.items.map((dto) =>
        mapAnimalDetectionFromApi(dto, this.getAnimalDetectionImageUrl(dto.id), baseUrl)
      ),
      total: res.total,
      page: res.page,
      pageSize: res.page_size,
      totalPages: res.total_pages,
      eligibleClearCount: res.eligible_clear_count ?? res.total,
    };
  },

  async getAnimalDetectionById(detectionId: string): Promise<AnimalDetectionRecord> {
    const baseUrl = getConfiguredApiBaseUrl();
    const dto = await apiRequest<ApiAnimalDetectionDto>(`/detections/${detectionId}`);
    return mapAnimalDetectionFromApi(dto, this.getAnimalDetectionImageUrl(dto.id), baseUrl);
  },

  async deleteAnimalDetection(
    detectionId: string,
    reason?: string,
    permanent: boolean = false
  ): Promise<{
    status: string;
    id: string;
    sourceFilename: string;
    deletedAt: string;
    deletedBy: string;
    storageCleaned: boolean;
    storagePreservedReason: string | null;
    recordsDeleted: number;
    reidRecordsDeleted: number;
    storageObjectsCleaned: number;
    storageObjectsPreserved: number;
    storageCleanupFailed: number;
  }> {
    const qs = new URLSearchParams();
    if (reason && reason.trim()) {
      qs.set('reason', reason.trim());
    }
    if (permanent) {
      qs.set('permanent', 'true');
    }
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    const res = await apiRequest<ApiAnimalDetectionDeleteDto>(
      `/detections/${detectionId}${suffix}`,
      { method: 'DELETE' }
    );
    return {
      status: res.status,
      id: res.id,
      sourceFilename: res.source_filename,
      deletedAt: res.deleted_at,
      deletedBy: res.deleted_by,
      storageCleaned: Boolean(res.storage_cleaned),
      storagePreservedReason: res.storage_preserved_reason ?? null,
      recordsDeleted: Number(res.records_deleted ?? 0),
      reidRecordsDeleted: Number(res.reid_records_deleted ?? 0),
      storageObjectsCleaned: Number(res.storage_objects_cleaned ?? (res.storage_cleaned ? 1 : 0)),
      storageObjectsPreserved: Number(res.storage_objects_preserved ?? 0),
      storageCleanupFailed: Number(res.storage_cleanup_failed ?? 0),
    };
  },

  async clearAnimalDetectionHistory(params: {
    processingStatus?: string;
    search?: string;
    reason?: string;
    permanent?: boolean;
  } = {}): Promise<{
    status: string;
    clearedCount: number;
    skippedUnauthorizedCount: number;
    storageObjectsCleaned: number;
    storageObjectsPreserved: number;
    storageCleanupFailed: number;
    permanent: boolean;
  }> {
    const qs = new URLSearchParams();
    if (params.processingStatus && params.processingStatus !== 'All') {
      qs.set('processing_status', params.processingStatus);
    }
    if (params.search && params.search.trim()) {
      qs.set('search', params.search.trim());
    }
    if (params.reason && params.reason.trim()) {
      qs.set('reason', params.reason.trim());
    }
    if (params.permanent) {
      qs.set('permanent', 'true');
    }
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    const res = await apiRequest<ApiAnimalDetectionClearDto>(`/detections${suffix}`, {
      method: 'DELETE',
    });
    return {
      status: res.status,
      clearedCount: res.cleared_count,
      skippedUnauthorizedCount: res.skipped_unauthorized_count,
      storageObjectsCleaned: res.storage_objects_cleaned,
      storageObjectsPreserved: res.storage_objects_preserved,
      storageCleanupFailed: Number(res.storage_cleanup_failed ?? 0),
      permanent: Boolean(res.permanent ?? params.permanent),
    };
  },

  async uploadAnimalDetectionImage(params: {
    file: File;
    countryCode?: string;
    admin1Region?: string;
    cameraId?: string;
    villageId?: string;
    latitude?: number;
    longitude?: number;
    locationName?: string;
    capturedAt?: string;
    autoCreateSighting?: boolean;
    idempotencyKey?: string;
    onProgress?: (percent: number) => void;
  }): Promise<AnimalDetectionRecord> {
    const baseUrl = getConfiguredApiBaseUrl();
    const formData = new FormData();
    formData.append('file', params.file);
    if (params.countryCode && params.countryCode.trim()) {
      formData.append('country_code', params.countryCode.trim().toUpperCase());
    }
    if (params.admin1Region && params.admin1Region.trim()) {
      formData.append('admin1_region', params.admin1Region.trim().toUpperCase());
    }
    if (params.cameraId && params.cameraId.trim()) {
      formData.append('camera_id', params.cameraId.trim());
    }
    if (params.villageId && params.villageId.trim()) {
      formData.append('village_id', params.villageId.trim());
    }
    if (params.latitude !== undefined && params.longitude !== undefined) {
      formData.append('latitude', String(params.latitude));
      formData.append('longitude', String(params.longitude));
    }
    if (params.locationName && params.locationName.trim()) {
      formData.append('location_name', params.locationName.trim());
    }
    if (params.capturedAt && params.capturedAt.trim()) {
      formData.append('captured_at', params.capturedAt.trim());
    }
    if (params.autoCreateSighting !== undefined) {
      formData.append('auto_create_sighting', String(params.autoCreateSighting));
    }
    if (params.idempotencyKey && params.idempotencyKey.trim()) {
      formData.append('idempotency_key', params.idempotencyKey.trim());
    }

    let dto: ApiAnimalDetectionDto;
    if (params.onProgress && typeof XMLHttpRequest !== 'undefined') {
      const url = `${baseUrl}/detections/upload`;
      dto = await new Promise<ApiAnimalDetectionDto>((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open('POST', url, true);
        const token = getStoredAuthToken();
        if (token) {
          xhr.setRequestHeader('Authorization', `Bearer ${token}`);
        }
        if (params.idempotencyKey && params.idempotencyKey.trim()) {
          xhr.setRequestHeader('Idempotency-Key', params.idempotencyKey.trim());
        }
        xhr.upload.onprogress = (evt) => {
          if (evt.lengthComputable && evt.total > 0) {
            params.onProgress?.(Math.min(100, Math.round((evt.loaded / evt.total) * 100)));
          }
        };
        xhr.onload = () => {
          let parsed: unknown = null;
          try {
            parsed = xhr.responseText ? JSON.parse(xhr.responseText) : null;
          } catch {
            parsed = null;
          }
          if (xhr.status >= 200 && xhr.status < 300) {
            resolve(parsed as ApiAnimalDetectionDto);
          } else {
            if (xhr.status === 401) {
              emitAuthUnauthorized();
            }
            const msg = extractApiErrorMessage(
              xhr.status,
              parsed,
              xhr.statusText || 'Animal detection upload failed'
            );
            reject(new ApiBridgeError(msg, xhr.status));
          }
        };
        xhr.onerror = () => {
          reject(
            new ApiBridgeError(
              `Network error uploading animal image to ${url}.`,
              0
            )
          );
        };
        xhr.send(formData);
      });
    } else {
      const headers: Record<string, string> = {};
      if (params.idempotencyKey && params.idempotencyKey.trim()) {
        headers['Idempotency-Key'] = params.idempotencyKey.trim();
      }
      dto = await apiRequest<ApiAnimalDetectionDto>('/detections/upload', {
        method: 'POST',
        body: formData,
        headers,
      });
    }

    return mapAnimalDetectionFromApi(dto, this.getAnimalDetectionImageUrl(dto.id), baseUrl);
  },

  // --- Phase 1: Uploaded Video-Based Animal Detection ---
  getVideoDetectionMediaUrl(jobId: string, variant: 'processed' | 'source' = 'processed'): string {
    const baseUrl = getConfiguredApiBaseUrl();
    return `${baseUrl}/detections/videos/${jobId}/video?variant=${variant}`;
  },

  getVideoDetectionThumbnailUrl(jobId: string): string {
    const baseUrl = getConfiguredApiBaseUrl();
    return `${baseUrl}/detections/videos/${jobId}/thumbnail`;
  },

  async uploadVideoForDetection(params: {
    file: File;
    sampleFps?: number;
    countryCode?: string;
    admin1Region?: string;
    cameraId?: string;
    villageId?: string;
    latitude?: number;
    longitude?: number;
    locationName?: string;
    capturedAt?: string;
    idempotencyKey?: string;
    onProgress?: (percent: number) => void;
  }): Promise<VideoDetectionJob> {
    const baseUrl = getConfiguredApiBaseUrl();
    const formData = new FormData();
    formData.append('file', params.file);
    if (params.sampleFps !== undefined) {
      formData.append('sample_fps', String(params.sampleFps));
    }
    if (params.countryCode && params.countryCode.trim()) {
      formData.append('country_code', params.countryCode.trim().toUpperCase());
    }
    if (params.admin1Region && params.admin1Region.trim()) {
      formData.append('admin1_region', params.admin1Region.trim().toUpperCase());
    }
    if (params.cameraId && params.cameraId.trim()) {
      formData.append('camera_id', params.cameraId.trim());
    }
    if (params.villageId && params.villageId.trim()) {
      formData.append('village_id', params.villageId.trim());
    }
    if (params.latitude !== undefined && params.longitude !== undefined) {
      formData.append('latitude', String(params.latitude));
      formData.append('longitude', String(params.longitude));
    }
    if (params.locationName && params.locationName.trim()) {
      formData.append('location_name', params.locationName.trim());
    }
    if (params.capturedAt && params.capturedAt.trim()) {
      formData.append('captured_at', params.capturedAt.trim());
    }
    if (params.idempotencyKey && params.idempotencyKey.trim()) {
      formData.append('idempotency_key', params.idempotencyKey.trim());
    }

    let dto: ApiVideoDetectionJobDto;
    if (params.onProgress && typeof XMLHttpRequest !== 'undefined') {
      const url = `${baseUrl}/detections/videos/upload`;
      dto = await new Promise<ApiVideoDetectionJobDto>((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open('POST', url, true);
        const token = getStoredAuthToken();
        if (token) {
          xhr.setRequestHeader('Authorization', `Bearer ${token}`);
        }
        if (params.idempotencyKey && params.idempotencyKey.trim()) {
          xhr.setRequestHeader('Idempotency-Key', params.idempotencyKey.trim());
        }
        xhr.upload.onprogress = (evt) => {
          if (evt.lengthComputable && evt.total > 0) {
            params.onProgress?.(Math.min(100, Math.round((evt.loaded / evt.total) * 100)));
          }
        };
        xhr.onload = () => {
          let parsed: unknown = null;
          try {
            parsed = xhr.responseText ? JSON.parse(xhr.responseText) : null;
          } catch {
            parsed = null;
          }
          if (xhr.status >= 200 && xhr.status < 300) {
            resolve(parsed as ApiVideoDetectionJobDto);
          } else {
            if (xhr.status === 401) {
              emitAuthUnauthorized();
            }
            const msg = extractApiErrorMessage(
              xhr.status,
              parsed,
              xhr.statusText || 'Video detection upload failed'
            );
            reject(new ApiBridgeError(msg, xhr.status));
          }
        };
        xhr.onerror = () => {
          reject(
            new ApiBridgeError(`Network error uploading video to ${url}.`, 0)
          );
        };
        xhr.send(formData);
      });
    } else {
      const headers: Record<string, string> = {};
      if (params.idempotencyKey && params.idempotencyKey.trim()) {
        headers['Idempotency-Key'] = params.idempotencyKey.trim();
      }
      dto = await apiRequest<ApiVideoDetectionJobDto>('/detections/videos/upload', {
        method: 'POST',
        body: formData,
        headers,
      });
    }

    return mapVideoJobFromApi(dto, baseUrl);
  },

  async getVideoDetectionJobs(params: {
    page?: number;
    pageSize?: number;
    status?: string;
    search?: string;
  } = {}): Promise<VideoDetectionJobListResult> {
    const baseUrl = getConfiguredApiBaseUrl();
    const qs = new URLSearchParams();
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 10));
    if (params.status && params.status !== 'All') {
      qs.set('status', params.status);
    }
    if (params.search && params.search.trim()) {
      qs.set('search', params.search.trim());
    }
    const res = await apiRequest<{
      items: ApiVideoDetectionJobDto[];
      total: number;
      page: number;
      page_size: number;
      total_pages: number;
    }>(`/detections/videos?${qs.toString()}`);

    return {
      items: res.items.map((dto) => mapVideoJobFromApi(dto, baseUrl)),
      total: res.total,
      page: res.page,
      pageSize: res.page_size,
      totalPages: res.total_pages,
    };
  },

  async getVideoDetectionJob(jobId: string, includeEvents = true): Promise<VideoDetectionJob> {
    const baseUrl = getConfiguredApiBaseUrl();
    const qs = includeEvents ? '' : '?include_events=false';
    const dto = await apiRequest<ApiVideoDetectionJobDto>(`/detections/videos/${jobId}${qs}`);
    return mapVideoJobFromApi(dto, baseUrl);
  },

  async getVideoDetectionStatus(jobId: string): Promise<VideoDetectionStatus> {
    const baseUrl = getConfiguredApiBaseUrl();
    const dto = await apiRequest<ApiVideoDetectionStatusDto>(
      `/detections/videos/${jobId}/status`
    );
    return mapVideoStatusFromApi(dto, baseUrl);
  },

  async getVideoDetectionEvents(
    jobId: string,
    params: {
      page?: number;
      pageSize?: number;
      species?: string;
      trackId?: number | null;
    } = {}
  ): Promise<VideoDetectionEventListResult> {
    const qs = new URLSearchParams();
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 25));
    if (params.species && params.species !== 'All') {
      qs.set('species', params.species);
    }
    if (params.trackId !== undefined && params.trackId !== null) {
      qs.set('track_id', String(params.trackId));
    }
    const res = await apiRequest<{
      job_id: string;
      items: ApiVideoDetectionEventDto[];
      total: number;
      page: number;
      page_size: number;
      total_pages: number;
    }>(`/detections/videos/${jobId}/events?${qs.toString()}`);

    return {
      jobId: res.job_id,
      items: res.items.map(mapVideoEventFromApi),
      total: res.total,
      page: res.page,
      pageSize: res.page_size,
      totalPages: res.total_pages,
    };
  },

  async cancelVideoDetectionJob(
    jobId: string,
    reason?: string
  ): Promise<VideoJobCancelResult> {
    const body = reason && reason.trim() ? JSON.stringify({ reason: reason.trim() }) : undefined;
    const dto = await apiRequest<ApiVideoJobCancelDto>(`/detections/videos/${jobId}/cancel`, {
      method: 'POST',
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body,
    });
    return {
      id: dto.id,
      status: dto.status,
      currentStage: dto.current_stage,
      progressPercent: Math.max(0, Math.min(100, Number(dto.progress_percent ?? 0))),
      cancellationRequestedAt: dto.cancellation_requested_at ?? null,
      cancelledAt: dto.cancelled_at ?? null,
      cancellationReason: dto.cancellation_reason ?? null,
      executionAttempt: Number(dto.execution_attempt ?? 1),
      workerTerminationPending: Boolean(dto.worker_termination_pending),
      message: dto.message,
    };
  },

  async retryVideoDetectionJob(jobId: string): Promise<VideoDetectionJob> {
    const baseUrl = getConfiguredApiBaseUrl();
    const dto = await apiRequest<ApiVideoDetectionJobDto>(`/detections/videos/${jobId}/retry`, {
      method: 'POST',
    });
    return mapVideoJobFromApi(dto, baseUrl);
  },

  async deleteVideoDetectionJob(
    jobId: string,
    options: { permanent?: boolean; reason?: string } = {}
  ): Promise<{
    status: string;
    id: string;
    sourceFilename: string;
    deletedAt: string;
    deletedBy: string;
    storageObjectsCleaned: number;
    storageObjectsPreserved: number;
    storageCleanupFailed: number;
    eventsDeleted: number;
    reidRecordsDeleted: number;
  }> {
    const qs = new URLSearchParams();
    if (options.reason && options.reason.trim()) {
      qs.set('reason', options.reason.trim());
    }
    if (options.permanent) {
      qs.set('permanent', 'true');
    }
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    const res = await apiRequest<{
      status: string;
      id: string;
      source_filename: string;
      deleted_at: string;
      deleted_by: string;
      storage_objects_cleaned: number;
      storage_objects_preserved?: number;
      storage_cleanup_failed?: number;
      events_deleted?: number;
      reid_records_deleted?: number;
    }>(`/detections/videos/${jobId}${suffix}`, {
      method: 'DELETE',
    });
    return {
      status: res.status,
      id: res.id,
      sourceFilename: res.source_filename,
      deletedAt: res.deleted_at,
      deletedBy: res.deleted_by,
      storageObjectsCleaned: Number(res.storage_objects_cleaned ?? 0),
      storageObjectsPreserved: Number(res.storage_objects_preserved ?? 0),
      storageCleanupFailed: Number(res.storage_cleanup_failed ?? 0),
      eventsDeleted: Number(res.events_deleted ?? 0),
      reidRecordsDeleted: Number(res.reid_records_deleted ?? 0),
    };
  },

  async getAnimalIdentities(
    params: AnimalRegistryFilterState = {}
  ): Promise<{ items: AnimalIdentitySummary[]; total: number }> {
    const baseUrl = getConfiguredApiBaseUrl();
    const qs = buildAnimalRegistryQueryParams(params);
    const res = await apiRequest<PaginatedApiResponse<ApiAnimalIdentitySummaryDto>>(
      `/animal-intelligence/animals?${qs.toString()}`,
      { cache: 'no-store' }
    );
    return {
      items: res.items.map((dto) => mapAnimalIdentitySummaryFromApi(dto, baseUrl)),
      total: res.total,
    };
  },

  async getReferenceTaxa(): Promise<{ items: TaxonReferenceItem[]; total: number }> {
    const res = await apiRequest<{
      items?: Array<{
        taxonomy_id: string;
        scientific_name: string;
        common_name: string;
        taxonomic_rank: string;
        hierarchy?: Record<string, string | null>;
        species_family?: string | null;
        aliases?: string[];
      }>;
      total?: number;
    }>('/animal-intelligence/taxonomy/taxa');
    const items: TaxonReferenceItem[] = (res.items || []).map((t) => ({
      taxonomyId: t.taxonomy_id,
      scientificName: t.scientific_name,
      commonName: t.common_name,
      taxonomicRank: t.taxonomic_rank,
      hierarchy: t.hierarchy || {},
      speciesFamily: t.species_family ?? null,
      aliases: Array.isArray(t.aliases) ? t.aliases : [],
    }));
    return {
      items,
      total: Number(res.total ?? items.length),
    };
  },

  async mergeAnimalIdentities(payload: {
    sourceAnimalId: string;
    targetAnimalId: string;
    reason?: string;
  }): Promise<AnimalMergeResult> {
    const dto = await apiRequest<ApiAnimalMergeResponseDto>('/animal-intelligence/animals/merge', {
      method: 'POST',
      body: JSON.stringify({
        source_animal_id: payload.sourceAnimalId,
        target_animal_id: payload.targetAnimalId,
        reason: payload.reason?.trim() || null,
      }),
    });
    return mapAnimalMergeResultFromApi(dto);
  },

  async getAnimalIdentityDetail(animalId: string): Promise<AnimalIdentityDetail> {
    const baseUrl = getConfiguredApiBaseUrl();
    const dto = await apiRequest<ApiAnimalIdentityDetailDto>(
      `/animal-intelligence/animals/${animalId}`,
      { cache: 'no-store' }
    );
    return mapAnimalIdentityDetailFromApi(dto, baseUrl);
  },

  async deleteAnimalIdentity(
    animalId: string,
    reasonOrOptions?: string | { reason?: string; expectedAnimalCode?: string }
  ): Promise<AnimalIdentityDeleteResult> {
    const cleanId = (animalId || '').trim();
    if (!cleanId) {
      throw new ApiBridgeError('Missing animal identity UUID for deletion.', 400);
    }
    const reason =
      typeof reasonOrOptions === 'string' ? reasonOrOptions : reasonOrOptions?.reason;
    const expectedAnimalCode =
      typeof reasonOrOptions === 'string' ? undefined : reasonOrOptions?.expectedAnimalCode;
    const qs = new URLSearchParams();
    if (reason && reason.trim()) {
      qs.set('reason', reason.trim());
    }
    if (expectedAnimalCode && expectedAnimalCode.trim()) {
      qs.set('expected_animal_code', expectedAnimalCode.trim());
    }
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    const dto = await apiRequest<{
      status: 'deleted' | 'already_deleted';
      id: string;
      animal_code?: string;
      species?: string;
      records_deleted?: number;
      source_detections_deleted?: number;
      reid_records_deleted?: number;
      storage_objects_cleaned?: number;
      storage_objects_preserved?: number;
      storage_cleanup_failed?: number;
      storage_preserved_reason?: string | null;
      deleted_at: string;
      deleted_by: string;
    }>(`/animal-intelligence/animals/${encodeURIComponent(cleanId)}${suffix}`, {
      method: 'DELETE',
      cache: 'no-store',
    });
    return {
      status: dto.status === 'already_deleted' ? 'already_deleted' : 'deleted',
      id: dto.id,
      animalCode: dto.animal_code || '',
      species: dto.species || '',
      recordsDeleted: Number(dto.records_deleted ?? 0),
      sourceDetectionsDeleted: Number(dto.source_detections_deleted ?? 0),
      reidRecordsDeleted: Number(dto.reid_records_deleted ?? 0),
      storageObjectsCleaned: Number(dto.storage_objects_cleaned ?? 0),
      storageObjectsPreserved: Number(dto.storage_objects_preserved ?? 0),
      storageCleanupFailed: Number(dto.storage_cleanup_failed ?? 0),
      storagePreservedReason: dto.storage_preserved_reason ?? null,
      deletedAt: dto.deleted_at,
      deletedBy: dto.deleted_by,
    };
  },

  async deleteAnimalHistoryItem(
    animalId: string,
    historyItemId: string,
    reason?: string
  ): Promise<AnimalHistoryDeleteResult> {
    const qs = new URLSearchParams();
    if (reason && reason.trim()) {
      qs.set('reason', reason.trim());
    }
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    const dto = await apiRequest<ApiAnimalHistoryDeleteDto>(
      `/animal-intelligence/animals/${animalId}/history/${historyItemId}${suffix}`,
      { method: 'DELETE' }
    );
    return {
      status: dto.status,
      animalId: dto.animal_id,
      animalCode: dto.animal_code,
      historyItemId: dto.history_item_id,
      preservedIdentity: Boolean(dto.preserved_identity),
      identityRemoved: Boolean(dto.identity_removed ?? !dto.preserved_identity),
      remainingHistoryCount: Number(dto.remaining_history_count ?? 0),
      updatedReferenceImageCount: Number(dto.updated_reference_image_count ?? 0),
      updatedTotalSightings: Number(dto.updated_total_sightings ?? 0),
      storageObjectsCleaned: Number(dto.storage_objects_cleaned ?? 0),
      storageObjectsPreserved: Number(dto.storage_objects_preserved ?? 0),
      storageCleanupFailed: Number(dto.storage_cleanup_failed ?? 0),
      deletedAt: dto.deleted_at,
      deletedBy: dto.deleted_by,
    };
  },

  async clearAnimalIdentityHistory(
    animalId: string,
    payload: {
      historyItemIds?: string[];
      clearAll?: boolean;
      sourceType?: 'image' | 'video' | 'cctv';
      reason?: string;
    }
  ): Promise<AnimalHistoryClearResult> {
    const dto = await apiRequest<ApiAnimalHistoryClearDto>(
      `/animal-intelligence/animals/${animalId}/history/clear`,
      {
        method: 'POST',
        body: JSON.stringify({
          history_item_ids: payload.historyItemIds ?? [],
          clear_all: Boolean(payload.clearAll),
          source_type: payload.sourceType ?? null,
          reason: payload.reason?.trim() || null,
        }),
      }
    );
    return {
      status: dto.status,
      animalId: dto.animal_id,
      animalCode: dto.animal_code,
      clearedCount: Number(dto.cleared_count ?? 0),
      skippedUnauthorizedCount: Number(dto.skipped_unauthorized_count ?? 0),
      preservedIdentity: Boolean(dto.preserved_identity),
      identityRemoved: Boolean(dto.identity_removed ?? !dto.preserved_identity),
      remainingHistoryCount: Number(dto.remaining_history_count ?? 0),
      updatedReferenceImageCount: Number(dto.updated_reference_image_count ?? 0),
      updatedTotalSightings: Number(dto.updated_total_sightings ?? 0),
      storageObjectsCleaned: Number(dto.storage_objects_cleaned ?? 0),
      storageObjectsPreserved: Number(dto.storage_objects_preserved ?? 0),
      storageCleanupFailed: Number(dto.storage_cleanup_failed ?? 0),
      deletedAt: dto.deleted_at,
      deletedBy: dto.deleted_by,
    };
  },

  async getAnimalIdentitySightings(animalId: string): Promise<AnimalSighting[]> {
    const res = await apiRequest<PaginatedApiResponse<ApiSightingDto>>(
      `/animal-intelligence/animals/${animalId}/sightings?page=1&page_size=50`
    );
    return res.items.map(mapSightingFromApi);
  },

  async getReidMatches(params: {
    page?: number;
    pageSize?: number;
    decision?: string;
    reviewStatus?: string;
    sourceType?: string;
    species?: string;
    needsReviewOnly?: boolean;
  } = {}): Promise<{ items: ReidMatchRecord[]; total: number }> {
    const baseUrl = getConfiguredApiBaseUrl();
    const qs = new URLSearchParams();
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 50));
    if (params.decision && params.decision !== 'All') qs.set('decision', params.decision);
    if (params.reviewStatus && params.reviewStatus !== 'All') {
      qs.set('review_status', params.reviewStatus);
    }
    if (params.sourceType && params.sourceType !== 'All') {
      qs.set('source_type', params.sourceType);
    }
    if (params.species && params.species !== 'All') qs.set('species', params.species);
    if (params.needsReviewOnly) qs.set('needs_review_only', 'true');
    const res = await apiRequest<PaginatedApiResponse<ApiReidMatchDto>>(
      `/animal-intelligence/matches?${qs.toString()}`,
      { cache: 'no-store' }
    );
    return {
      items: res.items.map((dto) => mapReidMatchFromApi(dto, baseUrl)),
      total: res.total,
    };
  },

  async deleteReidMatch(
    matchId: string,
    reason?: string
  ): Promise<ReidMatchDeleteResult> {
    const qs = new URLSearchParams();
    if (reason && reason.trim()) {
      qs.set('reason', reason.trim());
    }
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    const dto = await apiRequest<ApiReidMatchDeleteDto>(
      `/animal-intelligence/matches/${matchId}${suffix}`,
      { method: 'DELETE', cache: 'no-store' }
    );
    return {
      status: dto.status === 'already_deleted' ? 'already_deleted' : 'deleted',
      id: dto.id,
      sourceType: dto.source_type || 'image',
      species: dto.species || '',
      deletedSourceDetection: Boolean(dto.deleted_source_detection),
      recordsDeleted: Number(dto.records_deleted ?? 0),
      reidRecordsDeleted: Number(dto.reid_records_deleted ?? 0),
      affectedIdentityIds: Array.isArray(dto.affected_identity_ids)
        ? dto.affected_identity_ids
        : [],
      removedIdentityIds: Array.isArray(dto.removed_identity_ids)
        ? dto.removed_identity_ids
        : [],
      preservedIdentity: Boolean(dto.preserved_identity ?? !dto.identity_removed),
      identityRemoved: Boolean(dto.identity_removed),
      storageObjectsCleaned: Number(dto.storage_objects_cleaned ?? 0),
      storageObjectsPreserved: Number(dto.storage_objects_preserved ?? 0),
      storageCleanupFailed: Number(dto.storage_cleanup_failed ?? 0),
      storagePreservedReason: dto.storage_preserved_reason ?? null,
      deletedAt: dto.deleted_at,
      deletedBy: dto.deleted_by,
    };
  },

  async reviewReidMatch(
    matchId: string,
    payload: {
      action: 'confirm' | 'reject' | 'mark_needs_review' | 'reassign';
      reviewedBy?: string;
      reason?: string;
      targetAnimalIdentityId?: string;
      createNewIdentity?: boolean;
    }
  ): Promise<ReidMatchRecord> {
    const baseUrl = getConfiguredApiBaseUrl();
    const dto = await apiRequest<ApiReidMatchDto>(
      `/animal-intelligence/matches/${matchId}/review`,
      {
        method: 'POST',
        body: JSON.stringify({
          action: payload.action,
          reason: payload.reason?.trim() || null,
          target_animal_identity_id: payload.targetAnimalIdentityId || null,
          create_new_identity: Boolean(payload.createNewIdentity),
        }),
      }
    );
    return mapReidMatchFromApi(dto, baseUrl);
  },

  async getAlertRules(): Promise<AlertRuleRecord[]> {
    const res = await apiRequest<PaginatedApiResponse<ApiAlertRuleDto>>(
      '/animal-intelligence/alert-rules?page=1&page_size=100'
    );
    return res.items.map(mapAlertRuleFromApi);
  },

  async createAlertRule(input: AlertRuleCreateInput): Promise<AlertRuleRecord> {
    const dto = await apiRequest<ApiAlertRuleDto>('/animal-intelligence/alert-rules', {
      method: 'POST',
      body: JSON.stringify(mapAlertRuleToCreatePayload(input)),
    });
    return mapAlertRuleFromApi(dto);
  },

  async updateAlertRule(
    ruleId: string,
    updates: Partial<AlertRuleCreateInput>
  ): Promise<AlertRuleRecord> {
    const payload: Record<string, unknown> = {};
    if (updates.name !== undefined) payload.name = updates.name.trim();
    if (updates.speciesFilter !== undefined) payload.species_filter = updates.speciesFilter || null;
    if (updates.riskLevel !== undefined) payload.risk_level = updates.riskLevel;
    if (updates.villageId !== undefined) payload.village_id = updates.villageId || null;
    if (updates.zoneName !== undefined) payload.zone_name = updates.zoneName || null;
    if (updates.minRepeatCount !== undefined) payload.min_repeat_count = updates.minRepeatCount;
    if (updates.timeWindowMinutes !== undefined) payload.time_window_minutes = updates.timeWindowMinutes;
    if (updates.minSpeciesConfidence !== undefined) payload.min_species_confidence = updates.minSpeciesConfidence;
    if (updates.enabled !== undefined) payload.enabled = updates.enabled;
    if (updates.autoNotifyOfficer !== undefined) payload.auto_notify_officer = updates.autoNotifyOfficer;
    if (updates.autoDispatchIotBoundary !== undefined) {
      payload.auto_dispatch_iot_boundary = updates.autoDispatchIotBoundary;
    }
    if (updates.description !== undefined) payload.description = updates.description || null;
    const dto = await apiRequest<ApiAlertRuleDto>(`/animal-intelligence/alert-rules/${ruleId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
    return mapAlertRuleFromApi(dto);
  },

  async deleteAlertRule(ruleId: string): Promise<void> {
    await apiRequest<{ status: string; id: string }>(
      `/animal-intelligence/alert-rules/${ruleId}`,
      { method: 'DELETE' }
    );
  },

  async getForestOfficers(): Promise<ForestOfficerRecord[]> {
    const res = await apiRequest<PaginatedApiResponse<ApiForestOfficerDto>>(
      '/animal-intelligence/officers?page=1&page_size=100'
    );
    return res.items.map(mapForestOfficerFromApi);
  },

  async getAlertDeliveries(alertId?: string): Promise<AlertDeliveryAttemptRecord[]> {
    const qs = alertId ? `?alert_id=${encodeURIComponent(alertId)}&page=1&page_size=100` : '?page=1&page_size=100';
    const res = await apiRequest<PaginatedApiResponse<ApiAlertDeliveryAttemptDto>>(
      `/animal-intelligence/deliveries${qs}`
    );
    return res.items.map(mapAlertDeliveryAttemptFromApi);
  },

  async getIotEvents(): Promise<IotEventRecord[]> {
    const res = await apiRequest<PaginatedApiResponse<ApiIotEventDto>>(
      '/iot/events?page=1&page_size=100'
    );
    return res.items.map(mapIotEventFromApi);
  },

  async dispatchDevTestIotEvent(input: {
    cameraId?: string;
    deviceCode: string;
    species: string;
    animalIdentityId?: string;
    confidence: number;
    riskLevel: string;
  }): Promise<IotEventRecord> {
    const dto = await apiRequest<ApiIotEventDto>('/iot/events/dev-test', {
      method: 'POST',
      body: JSON.stringify({
        camera_id: input.cameraId || null,
        device_code: input.deviceCode.trim(),
        species: input.species.trim(),
        animal_identity_id: input.animalIdentityId || null,
        confidence: input.confidence,
        risk_level: input.riskLevel,
      }),
    });
    return mapIotEventFromApi(dto);
  },

  async acknowledgeIotEvent(
    eventId: string,
    cameraKey: string,
    acknowledgedBy?: string,
    ackNote?: string
  ): Promise<IotEventRecord> {
    const dto = await apiRequest<ApiIotEventDto>(`/iot/events/${eventId}/acknowledge`, {
      method: 'POST',
      headers: {
        'X-Camera-Key': cameraKey.trim(),
      },
      body: JSON.stringify({
        acknowledged_by: acknowledgedBy?.trim() || null,
        ack_note: ackNote?.trim() || null,
      }),
    });
    return mapIotEventFromApi(dto);
  },

  async retryIotEvent(eventId: string): Promise<IotEventRecord> {
    const dto = await apiRequest<ApiIotEventDto>(`/iot/events/${eventId}/retry`, {
      method: 'POST',
    });
    return mapIotEventFromApi(dto);
  },

  async executePrediction(
    species: SpeciesType,
    district: string,
    forecastWindow: 'Next 24 Hours' | 'Next 3 Days' | 'Next 7 Days' | 'Next 14 Days',
    options?: DemoPredictionOptions
  ): Promise<PredictionResult> {
    await new Promise((r) => setTimeout(r, 400));
    return generateDemoPrediction(species, district, forecastWindow, options);
  },

  async getTelemetry(): Promise<TelemetryCollar[]> {
    return getFromStorage<TelemetryCollar[]>(STORAGE_KEYS.TELEMETRY, INITIAL_TELEMETRY);
  },

  async getStaff(): Promise<UserStaff[]> {
    return getFromStorage<UserStaff[]>(STORAGE_KEYS.STAFF, INITIAL_STAFF);
  },

  async getSettings(): Promise<SystemSettings> {
    const stored = getFromStorage<Partial<SystemSettings>>(STORAGE_KEYS.SETTINGS, {});
    const activeUrl = readSavedApiBaseUrl() || getEnvApiBaseUrl();
    return {
      ...DEFAULT_SETTINGS,
      ...stored,
      fastApiBaseUrl: activeUrl,
    };
  },

  async updateSettings(settings: Partial<SystemSettings>): Promise<SystemSettings> {
    const current = await this.getSettings();
    let nextUrl = current.fastApiBaseUrl;

    if (settings.fastApiBaseUrl !== undefined) {
      const normalized = normalizeApiBaseUrl(settings.fastApiBaseUrl, '');
      if (!normalized || !isValidHttpApiUrl(normalized)) {
        throw new ApiBridgeError(
          `Invalid backend URL "${settings.fastApiBaseUrl}". Use a full http:// or https:// URL ending in /api/v1.`,
          0
        );
      }
      nextUrl = writeSavedApiBaseUrl(normalized);
    }

    const updated: SystemSettings = {
      ...current,
      ...settings,
      fastApiBaseUrl: nextUrl,
    };
    saveToStorage(STORAGE_KEYS.SETTINGS, updated);
    return updated;
  },

  async getAssistantStatus(): Promise<AssistantStatus> {
    const dto = await apiRequest<{
      configured: boolean;
      model: string;
      read_only: boolean;
      available_tools: string[];
      message?: string | null;
    }>('/assistant/status', { method: 'GET' });
    return {
      configured: Boolean(dto.configured),
      model: dto.model || 'gemini-4-hydrogen',
      readOnly: dto.read_only !== false,
      availableTools: Array.isArray(dto.available_tools) ? dto.available_tools : [],
      message: dto.message ?? null,
    };
  },

  async sendAssistantMessage(input: {
    message: string;
    history: AssistantHistoryPayloadItem[];
    activeDistrict?: string;
    activeDateRange?: string;
  }): Promise<{
    reply: string;
    model: string;
    toolsUsed: string[];
    sources: AssistantSourceRecord[];
    mapLocations: AssistantMapLocation[];
    generatedAt: string;
    readOnly: boolean;
  }> {
    const dto = await apiRequest<{
      reply: string;
      model: string;
      tools_used?: string[];
      sources?: Array<{ tool: string; label: string; record_count: number }>;
      map_locations?: Array<{
        id: string;
        label: string;
        kind: AssistantMapLocation['kind'];
        latitude: number;
        longitude: number;
        district?: string | null;
        risk_level?: string | null;
        risk_score?: number | null;
        subtitle?: string | null;
      }>;
      generated_at: string;
      read_only?: boolean;
    }>('/assistant/chat', {
      method: 'POST',
      body: JSON.stringify({
        message: input.message.trim(),
        history: input.history,
        active_district: input.activeDistrict || null,
        active_date_range: input.activeDateRange || null,
      }),
    });

    return {
      reply: dto.reply,
      model: dto.model,
      toolsUsed: Array.isArray(dto.tools_used) ? dto.tools_used : [],
      sources: Array.isArray(dto.sources)
        ? dto.sources.map((s) => ({
            tool: s.tool,
            label: s.label,
            recordCount: Number(s.record_count || 0),
          }))
        : [],
      mapLocations: Array.isArray(dto.map_locations)
        ? dto.map_locations.map((loc) => ({
            id: loc.id,
            label: loc.label,
            kind: loc.kind,
            latitude: Number(loc.latitude),
            longitude: Number(loc.longitude),
            district: loc.district ?? null,
            riskLevel: loc.risk_level ?? null,
            riskScore: loc.risk_score ?? null,
            subtitle: loc.subtitle ?? null,
          }))
        : [],
      generatedAt: dto.generated_at,
      readOnly: dto.read_only !== false,
    };
  },

  // --- Phase 2: Real-Time Live CCTV Wildlife Detection ---
  async getCctvCameras(): Promise<CctvCameraListResult> {
    const baseUrl = getConfiguredApiBaseUrl();
    const dto = await apiRequest<{
      items: ApiCctvCameraDto[];
      total: number;
      active_workers: number;
      max_active_cameras: number;
      worker_mode: string;
    }>('/cctv/cameras', { method: 'GET' });
    return {
      items: (dto.items ?? []).map((item) => mapCctvCameraFromApi(item, baseUrl)),
      total: Number(dto.total ?? 0),
      activeWorkers: Number(dto.active_workers ?? 0),
      maxActiveCameras: Number(dto.max_active_cameras ?? 4),
      workerMode: dto.worker_mode || 'embedded',
    };
  },

  async createCctvCamera(input: CctvCameraCreateInput): Promise<CctvCameraRecord> {
    const baseUrl = getConfiguredApiBaseUrl();
    const payload: Record<string, unknown> = {
      camera_code: input.cameraCode.trim(),
      name: input.name.trim(),
      location_name: input.locationName.trim(),
      forest_range: input.forestRange.trim(),
      district: input.district.trim(),
      village_id: input.villageId ? input.villageId.trim() : null,
      latitude: input.latitude,
      longitude: input.longitude,
      rtsp_url: input.rtspUrl.trim(),
      stream_username: input.streamUsername?.trim() || null,
      stream_password: input.streamPassword || null,
      enabled: input.enabled,
      confidence_threshold: input.confidenceThreshold,
      frame_interval_seconds: input.frameIntervalSeconds,
      input_width: input.inputWidth,
      detection_cooldown_seconds: input.detectionCooldownSeconds,
      reconnect_interval_seconds: input.reconnectIntervalSeconds,
      country_code: input.countryCode?.trim() ? input.countryCode.trim().toUpperCase() : null,
    };
    const dto = await apiRequest<ApiCctvCameraDto>('/cctv/cameras', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    return mapCctvCameraFromApi(dto, baseUrl);
  },

  async updateCctvCamera(
    cameraId: string,
    updates: CctvCameraUpdateInput
  ): Promise<CctvCameraRecord> {
    const baseUrl = getConfiguredApiBaseUrl();
    const payload: Record<string, unknown> = {};
    if (updates.name !== undefined) payload.name = updates.name.trim();
    if (updates.locationName !== undefined) payload.location_name = updates.locationName.trim();
    if (updates.forestRange !== undefined) payload.forest_range = updates.forestRange.trim();
    if (updates.district !== undefined) payload.district = updates.district.trim();
    if (updates.villageId !== undefined) payload.village_id = updates.villageId ? updates.villageId.trim() : null;
    if (updates.latitude !== undefined) payload.latitude = updates.latitude;
    if (updates.longitude !== undefined) payload.longitude = updates.longitude;
    if (updates.rtspUrl !== undefined && updates.rtspUrl.trim()) payload.rtsp_url = updates.rtspUrl.trim();
    if (updates.streamUsername !== undefined && updates.streamUsername.trim()) {
      payload.stream_username = updates.streamUsername.trim();
    }
    if (updates.streamPassword !== undefined && updates.streamPassword) {
      payload.stream_password = updates.streamPassword;
    }
    if (updates.clearCredentials) payload.clear_credentials = true;
    if (updates.enabled !== undefined) payload.enabled = updates.enabled;
    if (updates.confidenceThreshold !== undefined) payload.confidence_threshold = updates.confidenceThreshold;
    if (updates.frameIntervalSeconds !== undefined) payload.frame_interval_seconds = updates.frameIntervalSeconds;
    if (updates.inputWidth !== undefined) payload.input_width = updates.inputWidth;
    if (updates.detectionCooldownSeconds !== undefined) {
      payload.detection_cooldown_seconds = updates.detectionCooldownSeconds;
    }
    if (updates.reconnectIntervalSeconds !== undefined) {
      payload.reconnect_interval_seconds = updates.reconnectIntervalSeconds;
    }
    if (updates.countryCode !== undefined) {
      payload.country_code = updates.countryCode.trim() ? updates.countryCode.trim().toUpperCase() : null;
    }

    const dto = await apiRequest<ApiCctvCameraDto>(`/cctv/cameras/${cameraId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
    return mapCctvCameraFromApi(dto, baseUrl);
  },

  async deleteCctvCamera(cameraId: string): Promise<{ status: string; id: string; cameraCode?: string }> {
    const dto = await apiRequest<{ status: string; id: string; camera_code?: string }>(
      `/cctv/cameras/${cameraId}`,
      { method: 'DELETE' }
    );
    return { status: dto.status, id: dto.id, cameraCode: dto.camera_code };
  },

  async startCctvCamera(cameraId: string): Promise<CctvCameraRecord> {
    const baseUrl = getConfiguredApiBaseUrl();
    const dto = await apiRequest<ApiCctvCameraDto>(`/cctv/cameras/${cameraId}/start`, {
      method: 'POST',
    });
    return mapCctvCameraFromApi(dto, baseUrl);
  },

  async stopCctvCamera(cameraId: string): Promise<CctvCameraRecord> {
    const baseUrl = getConfiguredApiBaseUrl();
    const dto = await apiRequest<ApiCctvCameraDto>(`/cctv/cameras/${cameraId}/stop`, {
      method: 'POST',
    });
    return mapCctvCameraFromApi(dto, baseUrl);
  },

  async testCctvCameraConnection(cameraId: string): Promise<CctvConnectionTestResult> {
    const dto = await apiRequest<{
      camera_id: string;
      reachable: boolean;
      latency_ms: number;
      width?: number | null;
      height?: number | null;
      message: string;
    }>(`/cctv/cameras/${cameraId}/test-connection`, {
      method: 'POST',
    });
    return {
      cameraId: dto.camera_id,
      reachable: Boolean(dto.reachable),
      latencyMs: Number(dto.latency_ms ?? 0),
      width: dto.width ?? null,
      height: dto.height ?? null,
      message: dto.message,
    };
  },

  async getCctvEvents(params: {
    cameraId?: string;
    species?: string;
    page?: number;
    pageSize?: number;
  } = {}): Promise<CctvDetectionEventListResult> {
    const baseUrl = getConfiguredApiBaseUrl();
    const qs = new URLSearchParams();
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 25));
    if (params.cameraId && params.cameraId.trim()) {
      qs.set('camera_id', params.cameraId.trim());
    }
    if (params.species && params.species.trim()) {
      qs.set('species', params.species.trim());
    }
    const dto = await apiRequest<PaginatedApiResponse<ApiCctvDetectionEventDto>>(
      `/cctv/events?${qs.toString()}`,
      { method: 'GET' }
    );
    return {
      items: (dto.items ?? []).map((item) => mapCctvEventFromApi(item, baseUrl)),
      total: Number(dto.total ?? 0),
      page: Number(dto.page ?? 1),
      pageSize: Number(dto.page_size ?? 25),
      totalPages: Number(dto.total_pages ?? 1),
    };
  },

  async getCctvWorkersHealth(): Promise<CctvWorkerHealth> {
    const dto = await apiRequest<{
      worker_mode: string;
      active_workers: number;
      max_active_cameras: number;
      workers: Array<{
        camera_id: string;
        camera_code: string;
        alive: boolean;
        worker_status: string;
        connection_status: string;
        frames_read: number;
        frames_processed: number;
        frames_dropped: number;
        events_recorded: number;
        reconnect_attempts: number;
        active_tracks_count: number;
        last_frame_at?: string | null;
        last_connected_at?: string | null;
        last_detection_at?: string | null;
        last_detected_species?: string | null;
        last_error?: string | null;
      }>;
    }>('/cctv/workers/health', { method: 'GET' });
    return {
      workerMode: dto.worker_mode || 'embedded',
      activeWorkers: Number(dto.active_workers ?? 0),
      maxActiveCameras: Number(dto.max_active_cameras ?? 4),
      workers: (dto.workers ?? []).map((w) => ({
        cameraId: w.camera_id,
        cameraCode: w.camera_code,
        alive: Boolean(w.alive),
        workerStatus: w.worker_status,
        connectionStatus: w.connection_status,
        framesRead: Number(w.frames_read ?? 0),
        framesProcessed: Number(w.frames_processed ?? 0),
        framesDropped: Number(w.frames_dropped ?? 0),
        eventsRecorded: Number(w.events_recorded ?? 0),
        reconnectAttempts: Number(w.reconnect_attempts ?? 0),
        activeTracksCount: Number(w.active_tracks_count ?? 0),
        lastFrameAt: w.last_frame_at ?? null,
        lastConnectedAt: w.last_connected_at ?? null,
        lastDetectionAt: w.last_detection_at ?? null,
        lastDetectedSpecies: w.last_detected_species ?? null,
        lastError: w.last_error ?? null,
      })),
    };
  },

  // --- Individual Animal Movement Intelligence & Explainable Conflict Prediction ---
  async getIndividualAnimalMovement(
    animalId: string,
    params: {
      source?: string;
      dateFrom?: string;
      dateTo?: string;
      includeProvisional?: boolean;
      page?: number;
      pageSize?: number;
    } = {}
  ): Promise<IndividualAnimalMovement> {
    const baseUrl = getConfiguredApiBaseUrl();
    const qs = new URLSearchParams();
    if (params.source && params.source !== 'All') qs.set('source', params.source);
    if (params.dateFrom) qs.set('date_from', params.dateFrom);
    if (params.dateTo) qs.set('date_to', params.dateTo);
    if (params.includeProvisional !== undefined) {
      qs.set('include_provisional', String(params.includeProvisional));
    }
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 50));

    const resolveUrl = (raw?: string | null): string | null => {
      if (!raw) return null;
      if (/^https?:\/\//i.test(raw)) return raw;
      const origin = baseUrl.replace(/\/api\/v1\/?$/, '');
      return `${origin}${raw.startsWith('/') ? raw : `/${raw}`}`;
    };

    const mapObs = (o: Record<string, any>): MovementObservation => ({
      observationId: String(o.observation_id),
      animalId: o.animal_id ?? null,
      animalCode: o.animal_code ?? null,
      species: o.species ?? null,
      sourceType: String(o.source_type || 'image'),
      confidenceCategory: o.confidence_category || 'provisional',
      reviewStatus: o.review_status ?? null,
      observedAt: String(o.observed_at),
      latitude: o.latitude ?? null,
      longitude: o.longitude ?? null,
      hasValidCoordinates: Boolean(o.has_valid_coordinates),
      locationName: o.location_name ?? null,
      confidenceScore: o.confidence_score ?? null,
      similarityScore: o.similarity_score ?? null,
      reidDecision: o.reid_decision ?? null,
      reidMatchId: o.reid_match_id ?? null,
      cameraName: o.camera_name ?? null,
      videoFilename: o.video_filename ?? null,
      trackId: o.track_id ?? null,
      cropImageUrl: resolveUrl(o.crop_image_url),
      sourceMediaUrl: resolveUrl(o.source_media_url),
      sourceRecordId: o.source_record_id ?? null,
    });

    const dto = await apiRequest<Record<string, any>>(
      `/animal-intelligence/animals/${animalId}/movement?${qs.toString()}`,
      { method: 'GET' }
    );

    const hmm = dto.movement_state_estimate || {};
    const timeline = dto.timeline || {};
    const extent = dto.spatial_extent || null;

    return {
      animalId: String(dto.animal_id),
      animalCode: String(dto.animal_code),
      species: String(dto.species),
      scientificName: dto.scientific_name ?? null,
      verificationStatus: String(dto.verification_status || 'provisional'),
      status: String(dto.status || 'active'),
      profileImageUrl: resolveUrl(dto.profile_image_url),
      firstSeenAt: dto.first_seen_at ?? null,
      lastSeenAt: dto.last_seen_at ?? null,
      confirmedObservationsCount: Number(dto.confirmed_observations_count ?? 0),
      confirmedMappedCount: Number(dto.confirmed_mapped_count ?? 0),
      provisionalObservationsCount: Number(dto.provisional_observations_count ?? 0),
      provisionalMappedCount: Number(dto.provisional_mapped_count ?? 0),
      rejectedOrUncertainExcludedCount: Number(dto.rejected_or_uncertain_excluded_count ?? 0),
      invalidCoordinatesExcludedCount: Number(dto.invalid_coordinates_excluded_count ?? 0),
      deduplicatedEventsCount: Number(dto.deduplicated_events_count ?? 0),
      sourceCounts: dto.source_counts || {},
      sources: Array.isArray(dto.sources) ? dto.sources : [],
      routeLabel: String(
        dto.route_label || 'Inferred displacement between observations (not verified GPS tracking)'
      ),
      insufficientObservations: Boolean(dto.insufficient_observations),
      totalInferredDisplacementKm: Number(dto.total_inferred_displacement_km ?? 0),
      lastConfirmedObservation: dto.last_confirmed_observation
        ? mapObs(dto.last_confirmed_observation)
        : null,
      lastProvisionalObservation: dto.last_provisional_observation
        ? mapObs(dto.last_provisional_observation)
        : null,
      confirmedPoints: Array.isArray(dto.confirmed_points)
        ? dto.confirmed_points.map(mapObs)
        : [],
      provisionalPoints: Array.isArray(dto.provisional_points)
        ? dto.provisional_points.map(mapObs)
        : [],
      trajectorySegments: Array.isArray(dto.trajectory_segments)
        ? dto.trajectory_segments.map((s: Record<string, any>) => ({
            fromObservationId: String(s.from_observation_id),
            toObservationId: String(s.to_observation_id),
            fromObservedAt: String(s.from_observed_at),
            toObservedAt: String(s.to_observed_at),
            fromLat: Number(s.from_lat),
            fromLng: Number(s.from_lng),
            toLat: Number(s.to_lat),
            toLng: Number(s.to_lng),
            distanceKm: Number(s.distance_km),
            elapsedHours: Number(s.elapsed_hours),
            apparentDisplacementKmh: s.apparent_displacement_kmh ?? null,
            label: String(s.label || ''),
            flags: Array.isArray(s.flags) ? s.flags.map(String) : [],
          }))
        : [],
      flaggedAnomalies: Array.isArray(dto.flagged_anomalies) ? dto.flagged_anomalies : [],
      movementStateEstimate: {
        evaluated: Boolean(hmm.evaluated),
        advisoryOnly: Boolean(hmm.advisory_only ?? true),
        affectsIdentityVerification: Boolean(hmm.affects_identity_verification ?? false),
        minTransitionsRequired: Number(hmm.min_transitions_required ?? 5),
        validTransitionsAvailable: Number(hmm.valid_transitions_available ?? 0),
        dominantState: hmm.dominant_state ?? null,
        states: Array.isArray(hmm.states)
          ? hmm.states.map((st: Record<string, any>) => ({
              fromObservationId: String(st.from_observation_id),
              toObservationId: String(st.to_observation_id),
              state: String(st.state),
              distanceKm: Number(st.distance_km),
              elapsedHours: Number(st.elapsed_hours),
            }))
          : [],
        note: String(hmm.note || ''),
      },
      spatialExtent: extent
        ? {
            minLat: Number(extent.min_lat),
            maxLat: Number(extent.max_lat),
            minLng: Number(extent.min_lng),
            maxLng: Number(extent.max_lng),
            centerLat: Number(extent.center_lat),
            centerLng: Number(extent.center_lng),
          }
        : null,
      timeline: {
        items: Array.isArray(timeline.items) ? timeline.items.map(mapObs) : [],
        total: Number(timeline.total ?? 0),
        page: Number(timeline.page ?? 1),
        pageSize: Number(timeline.page_size ?? 50),
        totalPages: Number(timeline.total_pages ?? 1),
      },
    };
  },

  async getMovementObservations(params: {
    animalId?: string;
    species?: string;
    source?: string;
    confidenceCategory?: 'confirmed' | 'provisional' | 'All';
    dateFrom?: string;
    dateTo?: string;
    page?: number;
    pageSize?: number;
  } = {}): Promise<MovementObservationsPage> {
    const baseUrl = getConfiguredApiBaseUrl();
    const qs = new URLSearchParams();
    if (params.animalId) qs.set('animal_id', params.animalId);
    if (params.species && params.species !== 'All') qs.set('species', params.species);
    if (params.source && params.source !== 'All') qs.set('source', params.source);
    if (params.confidenceCategory && params.confidenceCategory !== 'All') {
      qs.set('confidence_category', params.confidenceCategory);
    }
    if (params.dateFrom) qs.set('date_from', params.dateFrom);
    if (params.dateTo) qs.set('date_to', params.dateTo);
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 25));

    const resolveUrl = (raw?: string | null): string | null => {
      if (!raw) return null;
      if (/^https?:\/\//i.test(raw)) return raw;
      const origin = baseUrl.replace(/\/api\/v1\/?$/, '');
      return `${origin}${raw.startsWith('/') ? raw : `/${raw}`}`;
    };

    const dto = await apiRequest<Record<string, any>>(
      `/animal-intelligence/movement/observations?${qs.toString()}`,
      { method: 'GET' }
    );
    return {
      items: Array.isArray(dto.items)
        ? dto.items.map((o: Record<string, any>) => ({
            observationId: String(o.observation_id),
            animalId: o.animal_id ?? null,
            animalCode: o.animal_code ?? null,
            species: o.species ?? null,
            sourceType: String(o.source_type || 'image'),
            confidenceCategory: o.confidence_category || 'provisional',
            reviewStatus: o.review_status ?? null,
            observedAt: String(o.observed_at),
            latitude: o.latitude ?? null,
            longitude: o.longitude ?? null,
            hasValidCoordinates: Boolean(o.has_valid_coordinates),
            locationName: o.location_name ?? null,
            confidenceScore: o.confidence_score ?? null,
            similarityScore: o.similarity_score ?? null,
            reidDecision: o.reid_decision ?? null,
            reidMatchId: o.reid_match_id ?? null,
            cameraName: o.camera_name ?? null,
            videoFilename: o.video_filename ?? null,
            trackId: o.track_id ?? null,
            cropImageUrl: resolveUrl(o.crop_image_url),
            sourceMediaUrl: resolveUrl(o.source_media_url),
            sourceRecordId: o.source_record_id ?? null,
          }))
        : [],
      total: Number(dto.total ?? 0),
      confirmedTotal: Number(dto.confirmed_total ?? 0),
      provisionalTotal: Number(dto.provisional_total ?? 0),
      deduplicatedCount: Number(dto.deduplicated_count ?? 0),
      page: Number(dto.page ?? 1),
      pageSize: Number(dto.page_size ?? 25),
      totalPages: Number(dto.total_pages ?? 1),
    };
  },

  async getConflictForecast(params: {
    horizonHours?: ForecastHorizonHours;
    division?: string;
    species?: string;
    dateFrom?: string;
    dateTo?: string;
    includeOverlays?: boolean;
    dataMode?: ForecastDataMode;
  } = {}): Promise<ConflictForecast> {
    const qs = new URLSearchParams();
    qs.set('horizon_hours', String(params.horizonHours ?? 24));
    qs.set('data_mode', params.dataMode ?? 'production');
    if (params.division && params.division !== 'All' && params.division !== 'All Divisions') {
      qs.set('division', params.division);
    }
    if (params.species && params.species !== 'All') qs.set('species', params.species);
    if (params.dateFrom) qs.set('date_from', params.dateFrom);
    if (params.dateTo) qs.set('date_to', params.dateTo);
    if (params.includeOverlays !== undefined) {
      qs.set('include_overlays', String(params.includeOverlays));
    }

    const mapZone = (z: Record<string, any>): PredictedConflictRiskZone => {
      const ev = z.supporting_evidence || {};
      return {
        zoneId: String(z.zone_id),
        zoneName: String(z.zone_name),
        zoneSource: z.zone_source === 'registered_risk_zone' ? 'registered_risk_zone' : 'spatial_grid_estimate',
        areaPrecisionNote: String(z.area_precision_note || ''),
        district: z.district ?? null,
        forestRange: z.forest_range ?? null,
        dominantSpecies: z.dominant_species ?? null,
        speciesBreakdown: z.species_breakdown || {},
        horizonHours: Number(z.horizon_hours || 24) as ForecastHorizonHours,
        riskScore: Number(z.risk_score ?? 0),
        riskCategory: (z.risk_category || 'Low') as ConflictRiskCategory,
        isHeuristicScore: Boolean(z.is_heuristic_score ?? true),
        calibratedProbability: z.calibrated_probability ?? null,
        provisionalOnlyCapped: Boolean(z.provisional_only_capped),
        centerLat: Number(z.center_lat),
        centerLng: Number(z.center_lng),
        polygonCoordinates: Array.isArray(z.polygon_coordinates) ? z.polygon_coordinates : [],
        contributingFactors: Array.isArray(z.contributing_factors)
          ? z.contributing_factors.map((f: Record<string, any>) => ({
              factorKey: String(f.factor_key),
              label: String(f.label),
              weight: Number(f.weight ?? 0),
              contributionPoints: Number(f.contribution_points ?? 0),
              rawValue: String(f.raw_value ?? ''),
              explanation: String(f.explanation ?? ''),
            }))
          : [],
        supportingEvidence: {
          historicalIncidentsCount: Number(ev.historical_incidents_count ?? 0),
          severeIncidentsCount: Number(ev.severe_incidents_count ?? 0),
          confirmedSightingsCount: Number(ev.confirmed_sightings_count ?? 0),
          provisionalSightingsCount: Number(ev.provisional_sightings_count ?? 0),
          nearbyVillagesCount: Number(ev.nearby_villages_count ?? 0),
          nearestVillageName: ev.nearest_village_name ?? null,
          nearestVillageDistanceKm: ev.nearest_village_distance_km ?? null,
          kdeIntensity: ev.kde_intensity ?? null,
          recentIncidentCodes: Array.isArray(ev.recent_incident_codes) ? ev.recent_incident_codes : [],
          recentAnimalCodes: Array.isArray(ev.recent_animal_codes) ? ev.recent_animal_codes : [],
        },
        dataFreshness: z.data_freshness ?? null,
        predictionTimestamp: String(z.prediction_timestamp),
        scoringVersion: String(z.scoring_version || 'wicps-explainable-baseline-v1.0'),
      };
    };

    const dto = await apiRequest<Record<string, any>>(
      `/conflict-prediction/forecast?${qs.toString()}`,
      { method: 'GET' }
    );
    const summary = dto.summary || {};
    const dr = dto.data_readiness;
    const dataReadiness: ForecastDataReadinessInfo | null = dr
      ? {
          dataMode: dr.data_mode === 'demo' ? 'demo' : 'production',
          isSyntheticDemo: Boolean(dr.is_synthetic_demo),
          readinessStatus: (dr.readiness_status || 'INSUFFICIENT DATA') as ReadinessStatus,
          isReadyForProductionAnalysis: Boolean(
            dr.is_production_ready ?? dr.is_ready_for_production_analysis
          ),
          dataQualityScore: Number(dr.data_quality_score ?? 0),
          verifiedIncidentsCount: Number(
            dr.verified_incidents_used ?? dr.verified_incidents_count ?? 0
          ),
          verifiedSightingsCount: Number(
            dr.verified_sightings_used ?? dr.verified_sightings_count ?? 0
          ),
          pendingUnverifiedCount: Number(
            dr.excluded_unverified_count ?? dr.pending_unverified_count ?? 0
          ),
          demoRecordsExcludedCount: Number(
            dr.excluded_synthetic_count ?? dr.demo_records_excluded_count ?? 0
          ),
          highCriticalAlertsSuppressed: Boolean(dr.high_critical_alerts_suppressed ?? true),
          warningBanner: dr.warning_message ?? dr.warning_banner ?? null,
          blockingReasons: Array.isArray(dr.blocking_reasons) ? dr.blocking_reasons : [],
        }
      : null;

    return {
      horizonHours: Number(dto.horizon_hours || 24) as ForecastHorizonHours,
      predictionTimestamp: String(dto.prediction_timestamp),
      scoringVersion: String(dto.scoring_version || 'wicps-explainable-baseline-v1.0'),
      isHeuristicScore: Boolean(dto.is_heuristic_score ?? true),
      calibratedProbabilityAvailable: Boolean(dto.calibrated_probability_available ?? false),
      calibrationNote: String(dto.calibration_note || ''),
      weatherDataAvailable: Boolean(dto.weather_data_available ?? false),
      weatherNote: String(dto.weather_note || ''),
      dataFreshness: dto.data_freshness ?? null,
      emptyStateReason: dto.empty_state_reason ?? null,
      summary: {
        totalZones: Number(summary.total_zones ?? 0),
        criticalZones: Number(summary.critical_zones ?? 0),
        highZones: Number(summary.high_zones ?? 0),
        mediumZones: Number(summary.medium_zones ?? 0),
        lowZones: Number(summary.low_zones ?? 0),
        totalIncidentsEvaluated: Number(summary.total_incidents_evaluated ?? 0),
        totalConfirmedSightingsEvaluated: Number(summary.total_confirmed_sightings_evaluated ?? 0),
        totalProvisionalSightingsEvaluated: Number(summary.total_provisional_sightings_evaluated ?? 0),
        deduplicatedSignalsCount: Number(summary.deduplicated_signals_count ?? 0),
      },
      riskZones: Array.isArray(dto.risk_zones) ? dto.risk_zones.map(mapZone) : [],
      overlays: Array.isArray(dto.overlays)
        ? dto.overlays.map((o: Record<string, any>) => ({
            id: String(o.id),
            layer: o.layer,
            species: String(o.species || 'Wildlife'),
            latitude: Number(o.latitude),
            longitude: Number(o.longitude),
            timestamp: String(o.timestamp),
            label: String(o.label || ''),
            severityOrStatus: o.severity_or_status ?? null,
            locationName: o.location_name ?? null,
          }))
        : [],
      dataReadiness,
    };
  },

  async getConflictRiskZoneDetail(
    zoneId: string,
    params: {
      horizonHours?: ForecastHorizonHours;
      division?: string;
      species?: string;
    } = {}
  ): Promise<PredictedRiskZoneDetail> {
    const qs = new URLSearchParams();
    qs.set('horizon_hours', String(params.horizonHours ?? 24));
    if (params.division && params.division !== 'All' && params.division !== 'All Divisions') {
      qs.set('division', params.division);
    }
    if (params.species && params.species !== 'All') qs.set('species', params.species);

    const dto = await apiRequest<Record<string, any>>(
      `/conflict-prediction/risk-zones/${encodeURIComponent(zoneId)}?${qs.toString()}`,
      { method: 'GET' }
    );
    const z = dto.zone || {};
    const ev = z.supporting_evidence || {};
    return {
      zone: {
        zoneId: String(z.zone_id),
        zoneName: String(z.zone_name),
        zoneSource: z.zone_source === 'registered_risk_zone' ? 'registered_risk_zone' : 'spatial_grid_estimate',
        areaPrecisionNote: String(z.area_precision_note || ''),
        district: z.district ?? null,
        forestRange: z.forest_range ?? null,
        dominantSpecies: z.dominant_species ?? null,
        speciesBreakdown: z.species_breakdown || {},
        horizonHours: Number(z.horizon_hours || 24) as ForecastHorizonHours,
        riskScore: Number(z.risk_score ?? 0),
        riskCategory: (z.risk_category || 'Low') as ConflictRiskCategory,
        isHeuristicScore: Boolean(z.is_heuristic_score ?? true),
        calibratedProbability: z.calibrated_probability ?? null,
        provisionalOnlyCapped: Boolean(z.provisional_only_capped),
        centerLat: Number(z.center_lat),
        centerLng: Number(z.center_lng),
        polygonCoordinates: Array.isArray(z.polygon_coordinates) ? z.polygon_coordinates : [],
        contributingFactors: Array.isArray(z.contributing_factors)
          ? z.contributing_factors.map((f: Record<string, any>) => ({
              factorKey: String(f.factor_key),
              label: String(f.label),
              weight: Number(f.weight ?? 0),
              contributionPoints: Number(f.contribution_points ?? 0),
              rawValue: String(f.raw_value ?? ''),
              explanation: String(f.explanation ?? ''),
            }))
          : [],
        supportingEvidence: {
          historicalIncidentsCount: Number(ev.historical_incidents_count ?? 0),
          severeIncidentsCount: Number(ev.severe_incidents_count ?? 0),
          confirmedSightingsCount: Number(ev.confirmed_sightings_count ?? 0),
          provisionalSightingsCount: Number(ev.provisional_sightings_count ?? 0),
          nearbyVillagesCount: Number(ev.nearby_villages_count ?? 0),
          nearestVillageName: ev.nearest_village_name ?? null,
          nearestVillageDistanceKm: ev.nearest_village_distance_km ?? null,
          kdeIntensity: ev.kde_intensity ?? null,
          recentIncidentCodes: Array.isArray(ev.recent_incident_codes) ? ev.recent_incident_codes : [],
          recentAnimalCodes: Array.isArray(ev.recent_animal_codes) ? ev.recent_animal_codes : [],
        },
        dataFreshness: z.data_freshness ?? null,
        predictionTimestamp: String(z.prediction_timestamp),
        scoringVersion: String(z.scoring_version || 'wicps-explainable-baseline-v1.0'),
      },
      nearbyIncidents: Array.isArray(dto.nearby_incidents) ? dto.nearby_incidents : [],
      nearbyConfirmedSightings: Array.isArray(dto.nearby_confirmed_sightings)
        ? dto.nearby_confirmed_sightings
        : [],
      nearbyProvisionalSightings: Array.isArray(dto.nearby_provisional_sightings)
        ? dto.nearby_provisional_sightings
        : [],
      nearbyVillages: Array.isArray(dto.nearby_villages) ? dto.nearby_villages : [],
      horizonComparison: Array.isArray(dto.horizon_comparison)
        ? dto.horizon_comparison.map((h: Record<string, any>) => ({
            horizonHours: Number(h.horizon_hours) as ForecastHorizonHours,
            riskScore: Number(h.risk_score ?? 0),
            riskCategory: (h.risk_category || 'Low') as ConflictRiskCategory,
          }))
        : [],
      weatherDataAvailable: Boolean(dto.weather_data_available ?? false),
      weatherNote: String(dto.weather_note || ''),
    };
  },

  async getPatrolRecommendations(params: {
    horizonHours?: ForecastHorizonHours;
    division?: string;
    species?: string;
    status?: string;
    dataMode?: ForecastDataMode;
    page?: number;
    pageSize?: number;
  } = {}): Promise<PatrolRecommendationsPage> {
    const qs = new URLSearchParams();
    qs.set('horizon_hours', String(params.horizonHours ?? 24));
    qs.set('data_mode', params.dataMode ?? 'production');
    if (params.division && params.division !== 'All' && params.division !== 'All Divisions') {
      qs.set('division', params.division);
    }
    if (params.species && params.species !== 'All') qs.set('species', params.species);
    if (params.status && params.status !== 'All') qs.set('status', params.status);
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 25));

    const dto = await apiRequest<Record<string, any>>(
      `/conflict-prediction/patrol-recommendations?${qs.toString()}`,
      { method: 'GET' }
    );

    const mapRec = (r: Record<string, any>): PatrolRecommendation => {
      const ev = r.supporting_evidence || {};
      return {
        recommendationKey: String(r.recommendation_key),
        zoneId: String(r.zone_id),
        zoneName: String(r.zone_name),
        district: r.district ?? null,
        forestRange: r.forest_range ?? null,
        horizonHours: Number(r.horizon_hours || 24) as ForecastHorizonHours,
        priority: (r.priority || 'Low') as ConflictRiskCategory,
        riskScore: Number(r.risk_score ?? 0),
        riskCategory: (r.risk_category || 'Low') as ConflictRiskCategory,
        dominantSpecies: r.dominant_species ?? null,
        centerLat: Number(r.center_lat),
        centerLng: Number(r.center_lng),
        recommendedWindow: String(r.recommended_window || ''),
        rationale: String(r.rationale || ''),
        supportingEvidence: {
          historicalIncidentsCount: Number(ev.historical_incidents_count ?? 0),
          severeIncidentsCount: Number(ev.severe_incidents_count ?? 0),
          confirmedSightingsCount: Number(ev.confirmed_sightings_count ?? 0),
          provisionalSightingsCount: Number(ev.provisional_sightings_count ?? 0),
          nearbyVillagesCount: Number(ev.nearby_villages_count ?? 0),
          nearestVillageName: ev.nearest_village_name ?? null,
          nearestVillageDistanceKm: ev.nearest_village_distance_km ?? null,
          kdeIntensity: ev.kde_intensity ?? null,
          recentIncidentCodes: Array.isArray(ev.recent_incident_codes) ? ev.recent_incident_codes : [],
          recentAnimalCodes: Array.isArray(ev.recent_animal_codes) ? ev.recent_animal_codes : [],
        },
        advisoryNotice: String(r.advisory_notice || ''),
        status: r.status === 'acknowledged' || r.status === 'dismissed' ? r.status : 'pending',
        actedBy: r.acted_by ?? null,
        actedAt: r.acted_at ?? null,
        actionReason: r.action_reason ?? null,
        actionNotes: r.action_notes ?? null,
        actionHistory: Array.isArray(r.action_history)
          ? r.action_history.map((a: Record<string, any>) => ({
              id: String(a.id),
              status: a.status === 'dismissed' ? 'dismissed' : 'acknowledged',
              reason: a.reason ?? null,
              notes: a.notes ?? null,
              actedBy: String(a.acted_by),
              actedAt: String(a.acted_at),
            }))
          : [],
      };
    };

    return {
      horizonHours: Number(dto.horizon_hours || 24) as ForecastHorizonHours,
      predictionTimestamp: String(dto.prediction_timestamp),
      scoringVersion: String(dto.scoring_version || 'wicps-explainable-baseline-v1.0'),
      advisoryNotice: String(dto.advisory_notice || ''),
      items: Array.isArray(dto.items) ? dto.items.map(mapRec) : [],
      total: Number(dto.total ?? 0),
      page: Number(dto.page ?? 1),
      pageSize: Number(dto.page_size ?? 25),
      totalPages: Number(dto.total_pages ?? 1),
    };
  },

  async actOnPatrolRecommendation(
    recommendationKey: string,
    payload: {
      action: 'acknowledge' | 'dismiss';
      zoneId: string;
      zoneName: string;
      horizonHours: ForecastHorizonHours;
      species?: string | null;
      riskScore: number;
      riskCategory: ConflictRiskCategory;
      reason?: string;
      notes?: string;
    }
  ): Promise<PatrolRecommendationActionResult> {
    const dto = await apiRequest<Record<string, any>>(
      `/conflict-prediction/patrol-recommendations/${encodeURIComponent(recommendationKey)}/action`,
      {
        method: 'POST',
        body: JSON.stringify({
          action: payload.action,
          zone_id: payload.zoneId,
          zone_name: payload.zoneName,
          horizon_hours: payload.horizonHours,
          species: payload.species ?? null,
          risk_score: payload.riskScore,
          risk_category: payload.riskCategory,
          reason: payload.reason?.trim() || null,
          notes: payload.notes?.trim() || null,
        }),
      }
    );
    return {
      id: String(dto.id),
      recommendationKey: String(dto.recommendation_key),
      zoneId: String(dto.zone_id),
      zoneName: String(dto.zone_name),
      horizonHours: Number(dto.horizon_hours || 24) as ForecastHorizonHours,
      status: dto.status === 'dismissed' ? 'dismissed' : 'acknowledged',
      reason: dto.reason ?? null,
      notes: dto.notes ?? null,
      actedBy: String(dto.acted_by),
      actedAt: String(dto.acted_at),
      patrolTableModified: Boolean(dto.patrol_table_modified ?? false),
      incidentTableModified: Boolean(dto.incident_table_modified ?? false),
    };
  },

  // --- Phase 4: Data Readiness, Bulk Ingestion & Verification Workflow ---
  async getDataReadinessSummary(): Promise<DataReadinessSummary> {
    const dto = await apiRequest<Record<string, any>>('/data-readiness/summary', {
      method: 'GET',
      cache: 'no-store',
    });
    const syn = dto.synthetic_isolation || {};
    return {
      readinessStatus: (dto.readiness_status || 'INSUFFICIENT DATA') as ReadinessStatus,
      isReadyForProductionAnalysis: Boolean(dto.is_ready_for_production_analysis),
      statusExplanation: String(dto.status_explanation || ''),
      blockingReasons: Array.isArray(dto.blocking_reasons) ? dto.blocking_reasons : [],
      dataQualityScore: Number(dto.data_quality_score ?? 0),
      dataQualityMethodology: String(dto.data_quality_methodology || ''),
      qualityFactors: Array.isArray(dto.quality_factors)
        ? dto.quality_factors.map((f: Record<string, any>) => ({
            key: String(f.key),
            label: String(f.label),
            score: Number(f.score ?? 0),
            weight: Number(f.weight ?? 0),
            weightedPoints: Number(f.weighted_points ?? 0),
            detail: String(f.detail || ''),
          }))
        : [],
      requirements: Array.isArray(dto.requirements)
        ? dto.requirements.map((r: Record<string, any>) => ({
            key: String(r.key),
            label: String(r.label),
            met: Boolean(r.met),
            currentValue: String(r.current_value ?? ''),
            requiredValue: String(r.required_value ?? ''),
            explanation: String(r.explanation || ''),
          }))
        : [],
      totalIncidents: Number(dto.total_incidents ?? 0),
      verifiedIncidents: Number(dto.verified_incidents ?? 0),
      pendingIncidents: Number(dto.pending_incidents ?? 0),
      rejectedIncidents: Number(dto.rejected_incidents ?? 0),
      totalSightings: Number(dto.total_sightings ?? 0),
      verifiedSightings: Number(dto.verified_sightings ?? 0),
      pendingSightings: Number(dto.pending_sightings ?? 0),
      rejectedSightings: Number(dto.rejected_sightings ?? 0),
      validGpsObservations: Number(dto.valid_gps_observations ?? 0),
      invalidGpsObservations: Number(dto.invalid_gps_observations ?? 0),
      gpsAnomalyFlaggedCount: Number(dto.gps_anomaly_flagged_count ?? 0),
      divisionsCovered: Array.isArray(dto.divisions_covered) ? dto.divisions_covered : [],
      speciesCovered: Array.isArray(dto.species_covered) ? dto.species_covered : [],
      sourceCoverage: Array.isArray(dto.source_coverage)
        ? dto.source_coverage.map((s: Record<string, any>) => ({
            sourceName: String(s.source_name || ''),
            recordType: s.record_type === 'sightings' ? 'sightings' : 'incidents',
            totalRecords: Number(s.total_records ?? 0),
            verifiedRecords: Number(s.verified_records ?? 0),
            pendingRecords: Number(s.pending_records ?? 0),
            rejectedRecords: Number(s.rejected_records ?? 0),
            latestTimestamp: s.latest_timestamp ?? null,
          }))
        : [],
      latestDataUpdate: dto.latest_data_update ?? null,
      evaluatedAt: String(dto.evaluated_at || new Date().toISOString()),
      syntheticIsolation: {
        demoIncidentsCount: Number(syn.demo_incidents_count ?? 0),
        demoSightingsCount: Number(syn.demo_sightings_count ?? 0),
        demoAlertsCount: Number(syn.demo_alerts_count ?? 0),
        demoMixedInProduction: Boolean(syn.demo_mixed_in_production ?? false),
        isolationPolicy: String(syn.isolation_policy || ''),
      },
    };
  },

  getImportTemplateUrl(datasetType: ImportDatasetType): string {
    const baseUrl = getConfiguredApiBaseUrl();
    return `${baseUrl}/data-readiness/templates/${datasetType}`;
  },

  async downloadImportTemplate(datasetType: ImportDatasetType): Promise<void> {
    const url = this.getImportTemplateUrl(datasetType);
    const token = getStoredAuthToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    const response = await fetch(url, {
      method: 'GET',
      headers,
      cache: 'no-store',
    });
    if (!response.ok) {
      let detail = `Unable to download ${datasetType} CSV template (HTTP ${response.status}).`;
      try {
        const errBody = await response.json();
        if (errBody && typeof errBody.detail === 'string') {
          detail = errBody.detail;
        }
      } catch {
        // Non-JSON error body
      }
      throw new ApiBridgeError(detail, response.status);
    }
    const blob = await response.blob();
    const objectUrl = URL.createObjectURL(blob);
    try {
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = `wicps_${datasetType}_import_template.csv`;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
    } finally {
      URL.revokeObjectURL(objectUrl);
    }
  },

  async previewBulkImport(params: {
    file: File;
    datasetType: ImportDatasetType;
    originalSource: string;
    notes?: string;
  }): Promise<ImportPreviewResult> {
    const formData = new FormData();
    formData.append('file', params.file);
    formData.append('dataset_type', params.datasetType);
    formData.append('original_source', params.originalSource.trim() || 'UP Forest Dept Upload');
    if (params.notes && params.notes.trim()) {
      formData.append('notes', params.notes.trim());
    }

    const dto = await apiRequest<Record<string, any>>('/data-readiness/imports/preview', {
      method: 'POST',
      body: formData,
    });
    const mapBatch = (b: Record<string, any>): ImportBatchSummary => ({
      id: String(b.id),
      batchCode: String(b.batch_code),
      datasetType: b.dataset_type === 'sightings' ? 'sightings' : 'incidents',
      originalSource: String(b.original_source || ''),
      originalFilename: String(b.original_filename || ''),
      fileFormat: b.file_format || 'csv',
      fileSizeBytes: Number(b.file_size_bytes ?? 0),
      fileSha256: String(b.file_sha256 || ''),
      status: b.status || 'preview',
      totalRows: Number(b.total_rows ?? 0),
      validRows: Number(b.valid_rows ?? 0),
      warningRows: Number(b.warning_rows ?? 0),
      invalidRows: Number(b.invalid_rows ?? 0),
      duplicateRows: Number(b.duplicate_rows ?? 0),
      importedRows: Number(b.imported_rows ?? 0),
      invalidGpsRows: Number(b.invalid_gps_rows ?? 0),
      validationSummary: b.validation_summary || {},
      submittedBy: String(b.submitted_by || ''),
      committedAt: b.committed_at ?? null,
      committedBy: b.committed_by ?? null,
      rolledBackAt: b.rolled_back_at ?? null,
      rolledBackBy: b.rolled_back_by ?? null,
      rollbackReason: b.rollback_reason ?? null,
      notes: b.notes ?? null,
      isDemo: Boolean(b.is_demo),
      createdAt: String(b.created_at),
      updatedAt: String(b.updated_at),
    });
    const mapRow = (r: Record<string, any>): ImportRowPreview => ({
      id: String(r.id),
      rowNumber: Number(r.row_number ?? 0),
      rowStatus: r.row_status || 'valid',
      gpsValid: Boolean(r.gps_valid ?? true),
      gpsFlags: Array.isArray(r.gps_flags) ? r.gps_flags : [],
      errors: Array.isArray(r.errors) ? r.errors : [],
      warnings: Array.isArray(r.warnings) ? r.warnings : [],
      rawPayload: r.raw_payload || {},
      normalizedPayload: r.normalized_payload ?? null,
      duplicateOfRecordId: r.duplicate_of_record_id ?? null,
      createdRecordId: r.created_record_id ?? null,
    });
    return {
      batch: mapBatch(dto.batch || {}),
      duplicateBatchDetected: Boolean(dto.duplicate_batch_detected),
      duplicateBatchCode: dto.duplicate_batch_code ?? null,
      canCommit: Boolean(dto.can_commit),
      commitNotice: String(dto.commit_notice || ''),
      rows: Array.isArray(dto.rows) ? dto.rows.map(mapRow) : [],
      rowsTruncated: Boolean(dto.rows_truncated),
    };
  },

  async commitImportBatch(
    batchId: string,
    payload: { includeWarningRows?: boolean; notes?: string } = {}
  ): Promise<ImportCommitResult> {
    const dto = await apiRequest<Record<string, any>>(
      `/data-readiness/imports/${encodeURIComponent(batchId)}/commit`,
      {
        method: 'POST',
        body: JSON.stringify({
          include_warning_rows: payload.includeWarningRows ?? true,
          notes: payload.notes?.trim() || null,
        }),
      }
    );
    const b = dto.batch || {};
    return {
      batch: {
        id: String(b.id),
        batchCode: String(b.batch_code),
        datasetType: b.dataset_type === 'sightings' ? 'sightings' : 'incidents',
        originalSource: String(b.original_source || ''),
        originalFilename: String(b.original_filename || ''),
        fileFormat: b.file_format || 'csv',
        fileSizeBytes: Number(b.file_size_bytes ?? 0),
        fileSha256: String(b.file_sha256 || ''),
        status: b.status || 'committed',
        totalRows: Number(b.total_rows ?? 0),
        validRows: Number(b.valid_rows ?? 0),
        warningRows: Number(b.warning_rows ?? 0),
        invalidRows: Number(b.invalid_rows ?? 0),
        duplicateRows: Number(b.duplicate_rows ?? 0),
        importedRows: Number(b.imported_rows ?? 0),
        invalidGpsRows: Number(b.invalid_gps_rows ?? 0),
        validationSummary: b.validation_summary || {},
        submittedBy: String(b.submitted_by || ''),
        committedAt: b.committed_at ?? null,
        committedBy: b.committed_by ?? null,
        rolledBackAt: b.rolled_back_at ?? null,
        rolledBackBy: b.rolled_back_by ?? null,
        rollbackReason: b.rollback_reason ?? null,
        notes: b.notes ?? null,
        isDemo: Boolean(b.is_demo),
        createdAt: String(b.created_at),
        updatedAt: String(b.updated_at),
      },
      importedCount: Number(dto.imported_count ?? 0),
      skippedInvalidCount: Number(dto.skipped_invalid_count ?? 0),
      skippedDuplicateCount: Number(dto.skipped_duplicate_count ?? 0),
      verificationStatusAssigned: 'PENDING',
      createdRecordIds: Array.isArray(dto.created_record_ids) ? dto.created_record_ids : [],
      message: String(dto.message || ''),
    };
  },

  async rollbackImportBatch(batchId: string, reason: string): Promise<ImportRollbackResult> {
    const dto = await apiRequest<Record<string, any>>(
      `/data-readiness/imports/${encodeURIComponent(batchId)}/rollback`,
      {
        method: 'POST',
        body: JSON.stringify({ reason: reason.trim() }),
      }
    );
    const b = dto.batch || {};
    return {
      batch: {
        id: String(b.id),
        batchCode: String(b.batch_code),
        datasetType: b.dataset_type === 'sightings' ? 'sightings' : 'incidents',
        originalSource: String(b.original_source || ''),
        originalFilename: String(b.original_filename || ''),
        fileFormat: b.file_format || 'csv',
        fileSizeBytes: Number(b.file_size_bytes ?? 0),
        fileSha256: String(b.file_sha256 || ''),
        status: b.status || 'rolled_back',
        totalRows: Number(b.total_rows ?? 0),
        validRows: Number(b.valid_rows ?? 0),
        warningRows: Number(b.warning_rows ?? 0),
        invalidRows: Number(b.invalid_rows ?? 0),
        duplicateRows: Number(b.duplicate_rows ?? 0),
        importedRows: Number(b.imported_rows ?? 0),
        invalidGpsRows: Number(b.invalid_gps_rows ?? 0),
        validationSummary: b.validation_summary || {},
        submittedBy: String(b.submitted_by || ''),
        committedAt: b.committed_at ?? null,
        committedBy: b.committed_by ?? null,
        rolledBackAt: b.rolled_back_at ?? null,
        rolledBackBy: b.rolled_back_by ?? null,
        rollbackReason: b.rollback_reason ?? null,
        notes: b.notes ?? null,
        isDemo: Boolean(b.is_demo),
        createdAt: String(b.created_at),
        updatedAt: String(b.updated_at),
      },
      removedPendingCount: Number(dto.removed_pending_count ?? 0),
      retainedVerifiedCount: Number(dto.retained_verified_count ?? 0),
      message: String(dto.message || ''),
    };
  },

  async listImportBatches(params: {
    datasetType?: string;
    status?: string;
    page?: number;
    pageSize?: number;
  } = {}): Promise<{ items: ImportBatchSummary[]; total: number }> {
    const qs = new URLSearchParams();
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 25));
    if (params.datasetType && params.datasetType !== 'All') {
      qs.set('dataset_type', params.datasetType);
    }
    if (params.status && params.status !== 'All') {
      qs.set('status', params.status);
    }
    const dto = await apiRequest<PaginatedApiResponse<Record<string, any>>>(
      `/data-readiness/imports?${qs.toString()}`,
      { method: 'GET', cache: 'no-store' }
    );
    return {
      total: Number(dto.total ?? 0),
      items: (dto.items || []).map((b) => ({
        id: String(b.id),
        batchCode: String(b.batch_code),
        datasetType: b.dataset_type === 'sightings' ? 'sightings' : 'incidents',
        originalSource: String(b.original_source || ''),
        originalFilename: String(b.original_filename || ''),
        fileFormat: b.file_format || 'csv',
        fileSizeBytes: Number(b.file_size_bytes ?? 0),
        fileSha256: String(b.file_sha256 || ''),
        status: b.status || 'preview',
        totalRows: Number(b.total_rows ?? 0),
        validRows: Number(b.valid_rows ?? 0),
        warningRows: Number(b.warning_rows ?? 0),
        invalidRows: Number(b.invalid_rows ?? 0),
        duplicateRows: Number(b.duplicate_rows ?? 0),
        importedRows: Number(b.imported_rows ?? 0),
        invalidGpsRows: Number(b.invalid_gps_rows ?? 0),
        validationSummary: b.validation_summary || {},
        submittedBy: String(b.submitted_by || ''),
        committedAt: b.committed_at ?? null,
        committedBy: b.committed_by ?? null,
        rolledBackAt: b.rolled_back_at ?? null,
        rolledBackBy: b.rolled_back_by ?? null,
        rollbackReason: b.rollback_reason ?? null,
        notes: b.notes ?? null,
        isDemo: Boolean(b.is_demo),
        createdAt: String(b.created_at),
        updatedAt: String(b.updated_at),
      })),
    };
  },

  async listVerificationQueue(params: {
    recordType?: string;
    verificationStatus?: string;
    search?: string;
    page?: number;
    pageSize?: number;
  } = {}): Promise<{ items: VerificationQueueItem[]; total: number }> {
    const qs = new URLSearchParams();
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 25));
    if (params.recordType && params.recordType !== 'All') {
      qs.set('record_type', params.recordType);
    }
    if (params.verificationStatus) {
      qs.set('verification_status', params.verificationStatus);
    }
    if (params.search && params.search.trim()) {
      qs.set('search', params.search.trim());
    }
    const dto = await apiRequest<PaginatedApiResponse<Record<string, any>>>(
      `/data-readiness/verification-queue?${qs.toString()}`,
      { method: 'GET', cache: 'no-store' }
    );
    return {
      total: Number(dto.total ?? 0),
      items: (dto.items || []).map((item) => ({
        recordType: item.record_type === 'sighting' ? 'sighting' : 'incident',
        recordId: String(item.record_id),
        recordCode: String(item.record_code),
        species: String(item.species),
        eventTimestamp: String(item.event_timestamp),
        locationLabel: String(item.location_label),
        district: String(item.district),
        forestRange: String(item.forest_range),
        latitude: Number(item.latitude),
        longitude: Number(item.longitude),
        gpsValid: Boolean(item.gps_valid ?? true),
        verificationStatus: (item.verification_status || 'PENDING') as VerificationStatus,
        originalSource: String(item.original_source || 'manual_entry'),
        importBatchId: item.import_batch_id ?? null,
        submittedBy: item.submitted_by ?? null,
        submittedAt: item.submitted_at ?? null,
        verifiedBy: item.verified_by ?? null,
        verifiedAt: item.verified_at ?? null,
        rejectionReason: item.rejection_reason ?? null,
        validationIssues: Array.isArray(item.validation_issues) ? item.validation_issues : [],
        rawRecord: item.raw_record ?? null,
        summaryText: String(item.summary_text || ''),
        isDemo: Boolean(item.is_demo),
      })),
    };
  },

  async decideVerification(
    recordType: 'incident' | 'sighting',
    recordId: string,
    payload: { decision: 'VERIFIED' | 'REJECTED'; reason?: string }
  ): Promise<VerificationDecisionResult> {
    const dto = await apiRequest<Record<string, any>>(
      `/data-readiness/verification/${recordType}/${encodeURIComponent(recordId)}`,
      {
        method: 'POST',
        body: JSON.stringify({
          decision: payload.decision,
          reason: payload.reason?.trim() || null,
        }),
      }
    );
    return {
      recordType: dto.record_type === 'sighting' ? 'sighting' : 'incident',
      recordId: String(dto.record_id),
      recordCode: String(dto.record_code),
      previousStatus: dto.previous_status as VerificationStatus,
      newStatus: dto.new_status as VerificationStatus,
      verifiedBy: String(dto.verified_by),
      verifiedAt: String(dto.verified_at),
      rejectionReason: dto.rejection_reason ?? null,
      auditLogId: String(dto.audit_log_id),
    };
  },

  async listVerificationAuditLogs(params: {
    recordType?: string;
    action?: string;
    page?: number;
    pageSize?: number;
  } = {}): Promise<{ items: VerificationAuditLogItem[]; total: number }> {
    const qs = new URLSearchParams();
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 50));
    if (params.recordType && params.recordType !== 'All') {
      qs.set('record_type', params.recordType);
    }
    if (params.action && params.action !== 'All') {
      qs.set('action', params.action);
    }
    const dto = await apiRequest<PaginatedApiResponse<Record<string, any>>>(
      `/data-readiness/audit-logs?${qs.toString()}`,
      { method: 'GET', cache: 'no-store' }
    );
    return {
      total: Number(dto.total ?? 0),
      items: (dto.items || []).map((a) => ({
        id: String(a.id),
        recordType: String(a.record_type),
        recordId: String(a.record_id),
        recordCode: a.record_code ?? null,
        action: String(a.action),
        previousStatus: a.previous_status ?? null,
        newStatus: a.new_status ?? null,
        actorName: String(a.actor_name),
        actorRole: a.actor_role ?? null,
        reason: a.reason ?? null,
        metadata: a.metadata ?? null,
        createdAt: String(a.created_at),
      })),
    };
  },

  // -------------------------------------------------------------------------
  // Night Watch & Smart Emergency Alert System (Part 1 + Part 2)
  // -------------------------------------------------------------------------

  async getNightWatchStatus(forestRange?: string): Promise<NightWatchStatus> {
    const qs = forestRange && forestRange !== 'all' ? `?forest_range=${encodeURIComponent(forestRange)}` : '';
    const dto = await apiRequest<Record<string, any>>(`/night-watch/status${qs}`, {
      method: 'GET',
      cache: 'no-store',
    });
    return {
      active: Boolean(dto.active),
      mode: (dto.mode || 'automatic') as NightWatchStatus['mode'],
      reason: String(dto.reason || ''),
      evaluatedAt: String(dto.evaluated_at || new Date().toISOString()),
      localTime: String(dto.local_time || ''),
      timezone: String(dto.timezone || 'Asia/Kolkata'),
      activeScheduleId: dto.active_schedule_id ?? null,
      activeScheduleName: dto.active_schedule_name ?? null,
      windowStartTime: dto.window_start_time ?? null,
      windowEndTime: dto.window_end_time ?? null,
      whatsappReady: Boolean(dto.whatsapp_ready),
      whatsappStatus: (dto.whatsapp_status || 'disabled') as NightWatchStatus['whatsappStatus'],
      whatsappDetail: String(dto.whatsapp_detail || ''),
      unacknowledgedAlerts: Number(dto.unacknowledged_alerts ?? 0),
      escalatedAlerts: Number(dto.escalated_alerts ?? 0),
      failedDeliveries: Number(dto.failed_deliveries ?? 0),
    };
  },

  async getNightWatchDashboard(forestRange?: string): Promise<NightWatchDashboard> {
    const qs = forestRange && forestRange !== 'all' ? `?forest_range=${encodeURIComponent(forestRange)}` : '';
    const dto = await apiRequest<Record<string, any>>(`/night-watch/dashboard${qs}`, {
      method: 'GET',
      cache: 'no-store',
    });
    const st = dto.status || {};
    const wp = dto.whatsapp_provider || {
      channel: 'whatsapp',
      enabled: false,
      configured: false,
      status: 'disabled',
      provider_name: 'meta_whatsapp_cloud',
      detail: 'WhatsApp provider disabled.',
    };
    return {
      status: {
        active: Boolean(st.active),
        mode: (st.mode || 'automatic') as NightWatchStatus['mode'],
        reason: String(st.reason || ''),
        evaluatedAt: String(st.evaluated_at || new Date().toISOString()),
        localTime: String(st.local_time || ''),
        timezone: String(st.timezone || 'Asia/Kolkata'),
        activeScheduleId: st.active_schedule_id ?? null,
        activeScheduleName: st.active_schedule_name ?? null,
        windowStartTime: st.window_start_time ?? null,
        windowEndTime: st.window_end_time ?? null,
        whatsappReady: Boolean(st.whatsapp_ready),
        whatsappStatus: (st.whatsapp_status || 'disabled') as NightWatchStatus['whatsappStatus'],
        whatsappDetail: String(st.whatsapp_detail || ''),
        unacknowledgedAlerts: Number(st.unacknowledged_alerts ?? 0),
        escalatedAlerts: Number(st.escalated_alerts ?? 0),
        failedDeliveries: Number(st.failed_deliveries ?? 0),
      },
      activeSchedulesCount: Number(dto.active_schedules_count ?? 0),
      monitoredZonesCount: Number(dto.monitored_zones_count ?? 0),
      activeNightAlertsCount: Number(dto.active_night_alerts_count ?? 0),
      criticalNightAlertsCount: Number(dto.critical_night_alerts_count ?? 0),
      unacknowledgedNightAlertsCount: Number(dto.unacknowledged_night_alerts_count ?? 0),
      escalatedNightAlertsCount: Number(dto.escalated_night_alerts_count ?? 0),
      failedDeliveriesCount: Number(dto.failed_deliveries_count ?? 0),
      sentWhatsappCount: Number(dto.sent_whatsapp_count ?? 0),
      last24hEventsCount: Number(dto.last_24h_events_count ?? 0),
      whatsappProvider: mapNotificationChannelStatusFromApi(wp),
      recentAlerts: (dto.recent_alerts || []).map(mapAlertFromApi),
      recentEvents: (dto.recent_events || []).map((ev: Record<string, any>): NightWatchEventSummary => ({
        id: String(ev.id),
        sourceType: String(ev.source_type),
        species: String(ev.species),
        confidence: Number(ev.confidence ?? 0),
        eventTimestamp: String(ev.event_timestamp),
        ingestedAt: String(ev.ingested_at),
        latitude: ev.latitude ?? null,
        longitude: ev.longitude ?? null,
        forestRange: ev.forest_range ?? null,
        riskZoneId: ev.risk_zone_id ?? null,
        zoneName: ev.zone_name ?? null,
        processingStatus: String(ev.processing_status),
        decisionReason: String(ev.decision_reason || ''),
        riskScore: Number(ev.risk_score ?? 0),
        severity: ev.severity ?? null,
        alertId: ev.alert_id ?? null,
        isHeuristicScore: Boolean(ev.is_heuristic_score ?? true),
        scoringVersion: String(ev.scoring_version || 'nw-heuristic-v1'),
        scoringBreakdown: ev.scoring_breakdown ?? null,
        evidenceRef: ev.evidence_ref ?? null,
        evidenceJson: ev.evidence_json ?? null,
      })),
    };
  },

  async getNightWatchAlerts(params?: {
    severity?: string;
    lifecycleStatus?: string;
    forestRange?: string;
    page?: number;
    pageSize?: number;
  }): Promise<{ total: number; items: AlertNotification[] }> {
    const qs = new URLSearchParams();
    qs.set('page', String(params?.page ?? 1));
    qs.set('page_size', String(params?.pageSize ?? 50));
    if (params?.severity && params.severity !== 'all') qs.set('severity', params.severity);
    if (
      params?.lifecycleStatus &&
      params.lifecycleStatus !== 'all' &&
      params.lifecycleStatus !== 'active' &&
      params.lifecycleStatus !== 'unacknowledged'
    ) {
      qs.set('lifecycle_status', params.lifecycleStatus);
    }
    if (params?.forestRange && params.forestRange !== 'all') {
      qs.set('forest_range', params.forestRange);
    }
    const dto = await apiRequest<PaginatedApiResponse<ApiAlertDto>>(
      `/night-watch/alerts?${qs.toString()}`,
      { method: 'GET', cache: 'no-store' }
    );
    return {
      total: Number(dto.total ?? 0),
      items: (dto.items || []).map(mapAlertFromApi),
    };
  },

  async getNightWatchAlertDetail(alertId: string): Promise<AlertDetailBundle> {
    const dto = await apiRequest<ApiAlertDetailDto>(`/night-watch/alerts/${alertId}`, {
      method: 'GET',
      cache: 'no-store',
    });
    return mapAlertDetailFromApi(dto);
  },

  async getNightWatchAlertEscalations(alertId: string): Promise<NightWatchEscalationEvent[]> {
    const dto = await apiRequest<{ total: number; items: Record<string, any>[] }>(
      `/night-watch/alerts/${alertId}/escalations`,
      { method: 'GET', cache: 'no-store' }
    );
    return (dto.items || []).map((e) => ({
      id: String(e.id),
      alertId: String(e.alert_id),
      policyId: e.policy_id ?? null,
      fromLevel: Number(e.from_level ?? 0),
      toLevel: Number(e.to_level ?? 0),
      fromOfficerId: e.from_officer_id ?? null,
      fromOfficerName: e.from_officer_name ?? null,
      toOfficerId: e.to_officer_id ?? null,
      toOfficerName: e.to_officer_name ?? null,
      triggerType: (e.trigger_type || 'timeout') as NightWatchEscalationEvent['triggerType'],
      reason: String(e.reason || ''),
      triggeredBy: e.triggered_by ?? null,
      deliveryAttemptId: e.delivery_attempt_id ?? null,
      idempotencyKey: e.idempotency_key ?? null,
      createdAt: String(e.created_at),
    }));
  },

  async performNightWatchAlertAction(
    alertId: string,
    action: 'acknowledge' | 'investigate' | 'action-taken' | 'resolve' | 'escalate',
    input?: { remarks?: string; targetOfficerId?: string }
  ): Promise<AlertNotification> {
    const dto = await apiRequest<ApiAlertDto>(`/night-watch/alerts/${alertId}/${action}`, {
      method: 'POST',
      body: JSON.stringify({
        remarks: input?.remarks?.trim() || null,
        target_officer_id: input?.targetOfficerId || null,
      }),
    });
    return mapAlertFromApi(dto);
  },

  async getNightWatchSchedules(): Promise<NightWatchSchedule[]> {
    const dto = await apiRequest<{ total: number; items: Record<string, any>[] }>(
      '/night-watch/schedules?page=1&page_size=100',
      { method: 'GET', cache: 'no-store' }
    );
    return (dto.items || []).map((s) => ({
      id: String(s.id),
      name: String(s.name),
      forestRange: s.forest_range ?? null,
      division: s.division ?? null,
      startTime: String(s.start_time),
      endTime: String(s.end_time),
      timezone: String(s.timezone || 'Asia/Kolkata'),
      daysOfWeek: Array.isArray(s.days_of_week) ? s.days_of_week.map(Number) : [0, 1, 2, 3, 4, 5, 6],
      isEnabled: Boolean(s.is_enabled),
      overrideMode: (s.override_mode || 'automatic') as NightWatchSchedule['overrideMode'],
      overrideReason: s.override_reason ?? null,
      overrideUntil: s.override_until ?? null,
      updatedBy: s.updated_by ?? null,
      createdAt: String(s.created_at),
      updatedAt: String(s.updated_at),
    }));
  },

  async createNightWatchSchedule(input: {
    name: string;
    forestRange?: string | null;
    startTime: string;
    endTime: string;
    timezone: string;
    daysOfWeek: number[];
    isEnabled: boolean;
    overrideMode?: 'automatic' | 'force_on' | 'force_off';
    overrideReason?: string | null;
  }): Promise<NightWatchSchedule> {
    const s = await apiRequest<Record<string, any>>('/night-watch/schedules', {
      method: 'POST',
      body: JSON.stringify({
        name: input.name.trim(),
        forest_range: input.forestRange?.trim() || null,
        start_time: input.startTime.trim(),
        end_time: input.endTime.trim(),
        timezone: input.timezone.trim() || 'Asia/Kolkata',
        days_of_week: input.daysOfWeek,
        is_enabled: input.isEnabled,
        override_mode: input.overrideMode || 'automatic',
        override_reason: input.overrideReason?.trim() || null,
      }),
    });
    return {
      id: String(s.id),
      name: String(s.name),
      forestRange: s.forest_range ?? null,
      division: s.division ?? null,
      startTime: String(s.start_time),
      endTime: String(s.end_time),
      timezone: String(s.timezone || 'Asia/Kolkata'),
      daysOfWeek: Array.isArray(s.days_of_week) ? s.days_of_week.map(Number) : [0, 1, 2, 3, 4, 5, 6],
      isEnabled: Boolean(s.is_enabled),
      overrideMode: (s.override_mode || 'automatic') as NightWatchSchedule['overrideMode'],
      overrideReason: s.override_reason ?? null,
      overrideUntil: s.override_until ?? null,
      updatedBy: s.updated_by ?? null,
      createdAt: String(s.created_at),
      updatedAt: String(s.updated_at),
    };
  },

  async updateNightWatchSchedule(
    scheduleId: string,
    updates: Partial<{
      name: string;
      startTime: string;
      endTime: string;
      isEnabled: boolean;
      overrideMode: 'automatic' | 'force_on' | 'force_off';
      overrideReason: string | null;
    }>
  ): Promise<NightWatchSchedule> {
    const payload: Record<string, unknown> = {};
    if (updates.name !== undefined) payload.name = updates.name;
    if (updates.startTime !== undefined) payload.start_time = updates.startTime;
    if (updates.endTime !== undefined) payload.end_time = updates.endTime;
    if (updates.isEnabled !== undefined) payload.is_enabled = updates.isEnabled;
    if (updates.overrideMode !== undefined) payload.override_mode = updates.overrideMode;
    if (updates.overrideReason !== undefined) payload.override_reason = updates.overrideReason;
    const s = await apiRequest<Record<string, any>>(`/night-watch/schedules/${scheduleId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
    return {
      id: String(s.id),
      name: String(s.name),
      forestRange: s.forest_range ?? null,
      division: s.division ?? null,
      startTime: String(s.start_time),
      endTime: String(s.end_time),
      timezone: String(s.timezone || 'Asia/Kolkata'),
      daysOfWeek: Array.isArray(s.days_of_week) ? s.days_of_week.map(Number) : [0, 1, 2, 3, 4, 5, 6],
      isEnabled: Boolean(s.is_enabled),
      overrideMode: (s.override_mode || 'automatic') as NightWatchSchedule['overrideMode'],
      overrideReason: s.override_reason ?? null,
      overrideUntil: s.override_until ?? null,
      updatedBy: s.updated_by ?? null,
      createdAt: String(s.created_at),
      updatedAt: String(s.updated_at),
    };
  },

  async getNightWatchZones(): Promise<NightWatchZoneConfig[]> {
    const dto = await apiRequest<{ total: number; items: Record<string, any>[] }>(
      '/night-watch/zones?page=1&page_size=100',
      { method: 'GET', cache: 'no-store' }
    );
    return (dto.items || []).map((z) => ({
      id: String(z.id),
      riskZoneId: String(z.risk_zone_id),
      zoneName: z.zone_name ?? null,
      forestRange: z.forest_range ?? null,
      district: z.district ?? null,
      isMonitored: Boolean(z.is_monitored),
      sensitivityLevel: (z.sensitivity_level || 'high') as NightWatchZoneConfig['sensitivityLevel'],
      restrictedHoursOnly: Boolean(z.restricted_hours_only ?? true),
      dangerSpeciesList: Array.isArray(z.danger_species_list) ? z.danger_species_list : [],
      minConfidence: Number(z.min_confidence ?? 0.6),
      cooldownMinutes: Number(z.cooldown_minutes ?? 15),
      priorityMultiplier: Number(z.priority_multiplier ?? 1.0),
      notes: z.notes ?? null,
      updatedBy: z.updated_by ?? null,
      createdAt: String(z.created_at),
      updatedAt: String(z.updated_at),
    }));
  },

  async getNightWatchEscalationPolicies(): Promise<NightWatchEscalationPolicy[]> {
    const dto = await apiRequest<{ total: number; items: Record<string, any>[] }>(
      '/night-watch/escalation-policies?page=1&page_size=100',
      { method: 'GET', cache: 'no-store' }
    );
    return (dto.items || []).map((p) => ({
      id: String(p.id),
      name: String(p.name),
      forestRange: p.forest_range ?? null,
      riskZoneId: p.risk_zone_id ?? null,
      minSeverity: (p.min_severity || 'High') as NightWatchEscalationPolicy['minSeverity'],
      ackTimeoutMinutes: Number(p.ack_timeout_minutes ?? 10),
      maxEscalationLevels: Number(p.max_escalation_levels ?? 3),
      primaryOfficerId: p.primary_officer_id ?? null,
      backupOfficerId: p.backup_officer_id ?? null,
      supervisorOfficerId: p.supervisor_officer_id ?? null,
      channels: Array.isArray(p.channels) ? p.channels : ['in_app'],
      criticalImmediateSupervisor: Boolean(p.critical_immediate_supervisor),
      isEnabled: Boolean(p.is_enabled),
      notes: p.notes ?? null,
      updatedBy: p.updated_by ?? null,
      createdAt: String(p.created_at),
      updatedAt: String(p.updated_at),
    }));
  },

  async createNightWatchEscalationPolicy(input: {
    name: string;
    forestRange?: string | null;
    minSeverity: 'Low' | 'Medium' | 'High' | 'Critical';
    ackTimeoutMinutes: number;
    maxEscalationLevels: number;
    primaryOfficerId?: string | null;
    backupOfficerId?: string | null;
    supervisorOfficerId?: string | null;
    channels: string[];
    criticalImmediateSupervisor: boolean;
    isEnabled: boolean;
    notes?: string | null;
  }): Promise<NightWatchEscalationPolicy> {
    const p = await apiRequest<Record<string, any>>('/night-watch/escalation-policies', {
      method: 'POST',
      body: JSON.stringify({
        name: input.name.trim(),
        forest_range: input.forestRange?.trim() || null,
        min_severity: input.minSeverity,
        ack_timeout_minutes: input.ackTimeoutMinutes,
        max_escalation_levels: input.maxEscalationLevels,
        primary_officer_id: input.primaryOfficerId || null,
        backup_officer_id: input.backupOfficerId || null,
        supervisor_officer_id: input.supervisorOfficerId || null,
        channels: input.channels,
        critical_immediate_supervisor: input.criticalImmediateSupervisor,
        is_enabled: input.isEnabled,
        notes: input.notes?.trim() || null,
      }),
    });
    return {
      id: String(p.id),
      name: String(p.name),
      forestRange: p.forest_range ?? null,
      riskZoneId: p.risk_zone_id ?? null,
      minSeverity: (p.min_severity || 'High') as NightWatchEscalationPolicy['minSeverity'],
      ackTimeoutMinutes: Number(p.ack_timeout_minutes ?? 10),
      maxEscalationLevels: Number(p.max_escalation_levels ?? 3),
      primaryOfficerId: p.primary_officer_id ?? null,
      backupOfficerId: p.backup_officer_id ?? null,
      supervisorOfficerId: p.supervisor_officer_id ?? null,
      channels: Array.isArray(p.channels) ? p.channels : ['in_app'],
      criticalImmediateSupervisor: Boolean(p.critical_immediate_supervisor),
      isEnabled: Boolean(p.is_enabled),
      notes: p.notes ?? null,
      updatedBy: p.updated_by ?? null,
      createdAt: String(p.created_at),
      updatedAt: String(p.updated_at),
    };
  },

  async updateNightWatchEscalationPolicy(
    policyId: string,
    updates: Partial<{
      name: string;
      ackTimeoutMinutes: number;
      maxEscalationLevels: number;
      primaryOfficerId: string | null;
      backupOfficerId: string | null;
      supervisorOfficerId: string | null;
      channels: string[];
      criticalImmediateSupervisor: boolean;
      isEnabled: boolean;
    }>
  ): Promise<NightWatchEscalationPolicy> {
    const payload: Record<string, unknown> = {};
    if (updates.name !== undefined) payload.name = updates.name;
    if (updates.ackTimeoutMinutes !== undefined) payload.ack_timeout_minutes = updates.ackTimeoutMinutes;
    if (updates.maxEscalationLevels !== undefined) payload.max_escalation_levels = updates.maxEscalationLevels;
    if (updates.primaryOfficerId !== undefined) payload.primary_officer_id = updates.primaryOfficerId;
    if (updates.backupOfficerId !== undefined) payload.backup_officer_id = updates.backupOfficerId;
    if (updates.supervisorOfficerId !== undefined) payload.supervisor_officer_id = updates.supervisorOfficerId;
    if (updates.channels !== undefined) payload.channels = updates.channels;
    if (updates.criticalImmediateSupervisor !== undefined) {
      payload.critical_immediate_supervisor = updates.criticalImmediateSupervisor;
    }
    if (updates.isEnabled !== undefined) payload.is_enabled = updates.isEnabled;
    const p = await apiRequest<Record<string, any>>(`/night-watch/escalation-policies/${policyId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
    return {
      id: String(p.id),
      name: String(p.name),
      forestRange: p.forest_range ?? null,
      riskZoneId: p.risk_zone_id ?? null,
      minSeverity: (p.min_severity || 'High') as NightWatchEscalationPolicy['minSeverity'],
      ackTimeoutMinutes: Number(p.ack_timeout_minutes ?? 10),
      maxEscalationLevels: Number(p.max_escalation_levels ?? 3),
      primaryOfficerId: p.primary_officer_id ?? null,
      backupOfficerId: p.backup_officer_id ?? null,
      supervisorOfficerId: p.supervisor_officer_id ?? null,
      channels: Array.isArray(p.channels) ? p.channels : ['in_app'],
      criticalImmediateSupervisor: Boolean(p.critical_immediate_supervisor),
      isEnabled: Boolean(p.is_enabled),
      notes: p.notes ?? null,
      updatedBy: p.updated_by ?? null,
      createdAt: String(p.created_at),
      updatedAt: String(p.updated_at),
    };
  },

  async evaluateNightWatchEscalations(): Promise<NightWatchEscalationSweepResult> {
    const dto = await apiRequest<Record<string, any>>('/night-watch/escalations/evaluate', {
      method: 'POST',
    });
    return {
      evaluatedAlerts: Number(dto.evaluated_alerts ?? 0),
      escalatedCount: Number(dto.escalated_count ?? 0),
      skippedCount: Number(dto.skipped_count ?? 0),
      events: (dto.events || []).map((e: Record<string, any>) => ({
        id: String(e.id),
        alertId: String(e.alert_id),
        policyId: e.policy_id ?? null,
        fromLevel: Number(e.from_level ?? 0),
        toLevel: Number(e.to_level ?? 0),
        fromOfficerId: e.from_officer_id ?? null,
        fromOfficerName: e.from_officer_name ?? null,
        toOfficerId: e.to_officer_id ?? null,
        toOfficerName: e.to_officer_name ?? null,
        triggerType: (e.trigger_type || 'timeout') as NightWatchEscalationEvent['triggerType'],
        reason: String(e.reason || ''),
        triggeredBy: e.triggered_by ?? null,
        deliveryAttemptId: e.delivery_attempt_id ?? null,
        idempotencyKey: e.idempotency_key ?? null,
        createdAt: String(e.created_at),
      })),
    };
  },

  async getNightWatchNotificationStatus(): Promise<NightWatchNotificationStatus> {
    const dto = await apiRequest<Record<string, any>>('/night-watch/notifications/status', {
      method: 'GET',
      cache: 'no-store',
    });
    return {
      whatsapp: mapNotificationChannelStatusFromApi(dto.whatsapp),
      inApp: mapNotificationChannelStatusFromApi(dto.in_app),
      sms: mapNotificationChannelStatusFromApi(dto.sms),
      autoDispatchEnabled: Boolean(dto.auto_dispatch_enabled),
      sweeperEnabled: Boolean(dto.sweeper_enabled),
      sweeperIntervalSeconds: Number(dto.sweeper_interval_seconds ?? 60),
      pendingRetries: Number(dto.pending_retries ?? 0),
      failedDeliveries: Number(dto.failed_deliveries ?? 0),
      sentWhatsappCount: Number(dto.sent_whatsapp_count ?? 0),
      deliveredWhatsappCount: Number(dto.delivered_whatsapp_count ?? 0),
      readWhatsappCount: Number(dto.read_whatsapp_count ?? 0),
      webhookVerificationConfigured: Boolean(dto.webhook_verification_configured),
      webhookSignatureEnforced: Boolean(dto.webhook_signature_enforced),
      templateName: String(dto.template_name || 'wicps_night_watch_alert'),
      apiVersion: String(dto.api_version || 'v21.0'),
    };
  },

  async getNightWatchNotifications(params?: {
    alertId?: string;
    status?: string;
    channel?: string;
    page?: number;
    pageSize?: number;
  }): Promise<{ total: number; items: AlertDeliveryRecord[] }> {
    const qs = new URLSearchParams();
    qs.set('page', String(params?.page ?? 1));
    qs.set('page_size', String(params?.pageSize ?? 50));
    if (params?.alertId) qs.set('alert_id', params.alertId);
    if (params?.status && params.status !== 'all') qs.set('status', params.status);
    if (params?.channel && params.channel !== 'all') qs.set('channel', params.channel);
    const dto = await apiRequest<{ total: number; items: ApiAlertDeliveryDto[] }>(
      `/night-watch/notifications?${qs.toString()}`,
      { method: 'GET', cache: 'no-store' }
    );
    return {
      total: Number(dto.total ?? 0),
      items: (dto.items || []).map(mapAlertDeliveryFromApi),
    };
  },

  async retryNightWatchNotification(deliveryId: string): Promise<AlertDeliveryRecord> {
    const dto = await apiRequest<ApiAlertDeliveryDto>(
      `/night-watch/notifications/${deliveryId}/retry`,
      { method: 'POST' }
    );
    return mapAlertDeliveryFromApi(dto);
  },

  async processDueNightWatchRetries(): Promise<NightWatchRetrySweepResult> {
    const dto = await apiRequest<Record<string, any>>(
      '/night-watch/notifications/process-retries',
      { method: 'POST' }
    );
    return {
      processedCount: Number(dto.processed_count ?? 0),
      sentCount: Number(dto.sent_count ?? 0),
      rescheduledCount: Number(dto.rescheduled_count ?? 0),
      deadLetteredCount: Number(dto.dead_lettered_count ?? 0),
      cancelledCount: Number(dto.cancelled_count ?? 0),
      skippedCount: Number(dto.skipped_count ?? 0),
    };
  },

  async getOfficeSecurityStatus(): Promise<OfficeSecurityModuleStatus> {
    const dto = await apiRequest<Record<string, any>>('/office-security/status');
    const rawCaps = (dto.capabilities || {}) as Record<string, Record<string, any>>;
    const capabilities: OfficeSecurityModuleStatus['capabilities'] = {};
    for (const [k, v] of Object.entries(rawCaps)) {
      capabilities[k] = {
        status: String(v.status ?? 'unknown'),
        availableInCodebase: Boolean(v.available_in_codebase),
        model: String(v.model ?? ''),
        notes: String(v.notes ?? ''),
      };
    }
    const mode = (dto.mode || {}) as Record<string, any>;
    return {
      module: String(dto.module ?? 'office_security'),
      disclaimer: String(dto.disclaimer ?? ''),
      scheduleConfigured: Boolean(dto.schedule_configured),
      mode: {
        effectiveMode: String(mode.effective_mode ?? 'unknown'),
        monitoringActive: Boolean(mode.monitoring_active),
        isRestrictedHours: Boolean(mode.is_restricted_hours),
        isOfficeOpen: Boolean(mode.is_office_open),
        isHoliday: Boolean(mode.is_holiday),
        isWorkingDay: Boolean(mode.is_working_day),
        overrideSource: mode.override_source ?? null,
        timezoneName: String(mode.timezone_name ?? 'Asia/Kolkata'),
        localTimestampIso: String(mode.local_timestamp_iso ?? ''),
        reason: String(mode.reason ?? ''),
      },
      capabilities,
    };
  },

  async getOfficeSecurityDashboard(): Promise<OfficeSecurityDashboard> {
    const dto = await apiRequest<Record<string, any>>('/office-security/dashboard');
    const rawCaps = (dto.capabilities || {}) as Record<string, Record<string, any>>;
    const capabilities: OfficeSecurityDashboard['capabilities'] = {};
    for (const [k, v] of Object.entries(rawCaps)) {
      capabilities[k] = {
        status: String(v.status ?? 'unknown'),
        availableInCodebase: Boolean(v.available_in_codebase),
        model: String(v.model ?? ''),
        notes: String(v.notes ?? ''),
      };
    }
    const mode = (dto.mode || {}) as Record<string, any>;
    const sched = dto.schedule_summary as Record<string, any> | null | undefined;
    return {
      totalCameras: Number(dto.total_cameras ?? 0),
      onlineCameras: Number(dto.online_cameras ?? 0),
      offlineCameras: Number(dto.offline_cameras ?? 0),
      activeWorkers: Number(dto.active_workers ?? 0),
      activeIncidents: Number(dto.active_incidents ?? 0),
      todayEvents: Number(dto.today_events ?? 0),
      highRiskEvents: Number(dto.high_risk_events ?? 0),
      alertDeliverySummary: (dto.alert_delivery_summary || {}) as Record<string, number>,
      cameraActivity: Array.isArray(dto.camera_activity)
        ? dto.camera_activity.map((c: Record<string, any>) => ({
            cameraId: String(c.camera_id ?? ''),
            cameraCode: String(c.camera_code ?? ''),
            name: String(c.name ?? ''),
            officeLocation: String(c.office_location ?? ''),
            connectionStatus: String(c.connection_status ?? 'offline'),
            eventCount: Number(c.event_count ?? 0),
            lastDetectionAt: c.last_detection_at ?? null,
          }))
        : [],
      recentEvents: Array.isArray(dto.recent_events)
        ? dto.recent_events.map((ev: Record<string, any>) => ({
            id: String(ev.id ?? ''),
            cameraId: ev.camera_id ?? null,
            zoneId: ev.zone_id ?? null,
            objectConfigId: ev.object_config_id ?? null,
            eventType: ev.event_type,
            severity: ev.severity,
            confidence: ev.confidence ?? null,
            eventTimestamp: String(ev.event_timestamp ?? ''),
            trackId: ev.track_id ?? null,
            durationSeconds: ev.duration_seconds ?? null,
            summary: String(ev.summary ?? ''),
            status: ev.status,
            assignedReviewerName: ev.assigned_reviewer_name ?? null,
            reviewNotes: ev.review_notes ?? null,
          }))
        : [],
      mode: {
        effectiveMode: String(mode.effective_mode ?? 'unknown'),
        monitoringActive: Boolean(mode.monitoring_active),
        isRestrictedHours: Boolean(mode.is_restricted_hours),
        isOfficeOpen: Boolean(mode.is_office_open),
        isHoliday: Boolean(mode.is_holiday),
        isWorkingDay: Boolean(mode.is_working_day),
        overrideSource: mode.override_source ?? null,
        timezoneName: String(mode.timezone_name ?? 'Asia/Kolkata'),
        localTimestampIso: String(mode.local_timestamp_iso ?? ''),
        reason: String(mode.reason ?? ''),
      },
      scheduleSummary: sched
        ? {
            id: sched.id ?? null,
            name: String(sched.name ?? ''),
            openingTime: String(sched.opening_time ?? '10:00'),
            closingTime: String(sched.closing_time ?? '22:00'),
            restrictedStartTime: String(sched.restricted_start_time ?? '22:00'),
            restrictedEndTime: String(sched.restricted_end_time ?? '06:00'),
            timezoneName: String(sched.timezone_name ?? 'Asia/Kolkata'),
            manualOverrideMode: String(sched.manual_override_mode ?? 'auto'),
            enabled: Boolean(sched.enabled),
            configured: Boolean(sched.configured),
          }
        : null,
      capabilities,
    };
  },

  // ---------------------------------------------------------------------------
  // Office Security Phase 2–7 Full API Methods
  // ---------------------------------------------------------------------------

  getOfficeSecurityCameraPreviewUrl(cameraId: string, cacheBust?: number | string): string {
    const base = getConfiguredApiBaseUrl().replace(/\/+$/, '');
    const qs = cacheBust !== undefined ? `?t=${encodeURIComponent(String(cacheBust))}` : '';
    return `${base}/office-security/cameras/${encodeURIComponent(cameraId)}/preview.jpg${qs}`;
  },

  getOfficeSecurityEvidenceFileUrl(evidenceId: string): string {
    const base = getConfiguredApiBaseUrl().replace(/\/+$/, '');
    return `${base}/office-security/evidence/${encodeURIComponent(evidenceId)}/file`;
  },

  async downloadOfficeSecurityEvidence(evidenceId: string, fallbackName?: string): Promise<void> {
    const base = getConfiguredApiBaseUrl().replace(/\/+$/, '');
    const url = `${base}/office-security/evidence/${encodeURIComponent(evidenceId)}/download`;
    const token = getStoredAuthToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    const res = await fetch(url, { headers, cache: 'no-store' });
    if (!res.ok) {
      if (res.status === 401) {
        apiRequestCoordinator.invalidateAll();
        emitAuthUnauthorized();
      }
      let detail = `Failed to download evidence (HTTP ${res.status}).`;
      try {
        const body = await res.json();
        if (body && typeof body.detail === 'string') detail = body.detail;
      } catch {
        // Ignore non-JSON error bodies
      }
      if (res.status === 404 && /not found/i.test(detail)) {
        detail = `${detail} (GET ${url}). Verify the backend container/service is rebuilt with the Office Security router registered under /api/v1 and the evidence file exists.`;
      }
      throw new ApiBridgeError(detail, res.status);
    }
    const blob = await res.blob();
    const disp = res.headers.get('content-disposition') || '';
    const nameMatch = /filename="?([^"]+)"?/i.exec(disp);
    const filename = nameMatch?.[1] || fallbackName || `wicps-evidence-${evidenceId.slice(0, 8)}`;
    const blobUrl = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = blobUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(blobUrl), 5000);
  },

  async listAvailableCctvCamerasForOffice(): Promise<AvailableCctvCamera[]> {
    const dto = await apiRequest<{ total: number; items: Record<string, any>[] }>(
      '/office-security/available-cctv-cameras'
    );
    return (dto.items || []).map((c) => ({
      id: String(c.id),
      cameraCode: String(c.camera_code ?? ''),
      name: String(c.name ?? ''),
      zoneName: c.zone_name ?? null,
      maskedStreamHint: String(c.masked_stream_hint ?? ''),
      streamProtocol: String(c.stream_protocol ?? 'rtsp'),
      connectionStatus: String(c.connection_status ?? 'offline'),
      nightWatchWorkerRunning: Boolean(c.night_watch_worker_running),
      alreadyLinkedOfficeCameraId: c.already_linked_office_camera_id ?? null,
      duplicateStreamWarning: Boolean(c.duplicate_stream_warning),
    }));
  },

  async listOfficeSecurityCameras(): Promise<OfficeSecurityCamera[]> {
    const dto = await apiRequest<{ total: number; items: Record<string, any>[] }>(
      '/office-security/cameras'
    );
    return (dto.items || []).map((c) => ({
      id: String(c.id),
      cameraCode: String(c.camera_code ?? ''),
      name: String(c.name ?? ''),
      officeLocation: String(c.office_location ?? ''),
      building: c.building ?? null,
      floorLabel: c.floor_label ?? null,
      areaLabel: c.area_label ?? null,
      linkedCctvCameraId: c.linked_cctv_camera_id ?? null,
      duplicateStreamWarning: Boolean(c.duplicate_stream_warning),
      workerRunning: Boolean(c.worker_running),
      streamProtocol: String(c.stream_protocol ?? 'rtsp'),
      maskedStreamHint: String(c.masked_stream_hint ?? ''),
      hasCredentials: Boolean(c.has_credentials),
      hasPreview: Boolean(c.has_preview),
      enabled: Boolean(c.enabled),
      monitoringDesired: Boolean(c.monitoring_desired),
      connectionStatus: String(c.connection_status ?? 'offline'),
      workerStatus: String(c.worker_status ?? 'stopped'),
      confidenceThreshold: Number(c.confidence_threshold ?? 0.45),
      frameIntervalSeconds: Number(c.frame_interval_seconds ?? 1.0),
      inputWidth: Number(c.input_width ?? 640),
      detectionCooldownSeconds: Number(c.detection_cooldown_seconds ?? 90),
      reconnectIntervalSeconds: Number(c.reconnect_interval_seconds ?? 10),
      lastConnectedAt: c.last_connected_at ?? null,
      lastHeartbeatAt: c.last_heartbeat_at ?? null,
      lastDetectionAt: c.last_detection_at ?? null,
      lastError: c.last_error ?? null,
      createdAt: String(c.created_at ?? ''),
      updatedAt: String(c.updated_at ?? ''),
    }));
  },

  async createOfficeSecurityCamera(input: OfficeSecurityCameraInput): Promise<OfficeSecurityCamera> {
    const c = await apiRequest<Record<string, any>>('/office-security/cameras', {
      method: 'POST',
      body: JSON.stringify({
        camera_code: input.cameraCode,
        name: input.name,
        office_location: input.officeLocation,
        building: input.building || null,
        floor_label: input.floorLabel || null,
        area_label: input.areaLabel || null,
        stream_url: input.streamUrl || '',
        username: input.username ?? null,
        password: input.password ?? null,
        enabled: input.enabled ?? true,
        confidence_threshold: input.confidenceThreshold ?? 0.45,
        frame_interval_seconds: input.frameIntervalSeconds ?? 1.0,
        input_width: input.inputWidth ?? 640,
        detection_cooldown_seconds: input.detectionCooldownSeconds ?? 90,
        reconnect_interval_seconds: input.reconnectIntervalSeconds ?? 10,
      }),
    });
    return {
      id: String(c.id),
      cameraCode: String(c.camera_code ?? ''),
      name: String(c.name ?? ''),
      officeLocation: String(c.office_location ?? ''),
      building: c.building ?? null,
      floorLabel: c.floor_label ?? null,
      areaLabel: c.area_label ?? null,
      linkedCctvCameraId: c.linked_cctv_camera_id ?? null,
      duplicateStreamWarning: Boolean(c.duplicate_stream_warning),
      workerRunning: Boolean(c.worker_running),
      streamProtocol: String(c.stream_protocol ?? 'rtsp'),
      maskedStreamHint: String(c.masked_stream_hint ?? ''),
      hasCredentials: Boolean(c.has_credentials),
      hasPreview: Boolean(c.has_preview),
      enabled: Boolean(c.enabled),
      monitoringDesired: Boolean(c.monitoring_desired),
      connectionStatus: String(c.connection_status ?? 'offline'),
      workerStatus: String(c.worker_status ?? 'stopped'),
      confidenceThreshold: Number(c.confidence_threshold ?? 0.45),
      frameIntervalSeconds: Number(c.frame_interval_seconds ?? 1.0),
      inputWidth: Number(c.input_width ?? 640),
      detectionCooldownSeconds: Number(c.detection_cooldown_seconds ?? 90),
      reconnectIntervalSeconds: Number(c.reconnect_interval_seconds ?? 10),
      lastConnectedAt: c.last_connected_at ?? null,
      lastHeartbeatAt: c.last_heartbeat_at ?? null,
      lastDetectionAt: c.last_detection_at ?? null,
      lastError: c.last_error ?? null,
      createdAt: String(c.created_at ?? ''),
      updatedAt: String(c.updated_at ?? ''),
    };
  },

  async linkCctvCameraToOfficeSecurity(input: {
    cctvCameraId: string;
    cameraCode?: string;
    name?: string;
    officeLocation: string;
    building?: string;
    floorLabel?: string;
    areaLabel?: string;
  }): Promise<OfficeSecurityCamera> {
    const c = await apiRequest<Record<string, any>>('/office-security/cameras/link-cctv', {
      method: 'POST',
      body: JSON.stringify({
        cctv_camera_id: input.cctvCameraId,
        camera_code: input.cameraCode || null,
        name: input.name || null,
        office_location: input.officeLocation,
        building: input.building || null,
        floor_label: input.floorLabel || null,
        area_label: input.areaLabel || null,
      }),
    });
    return {
      id: String(c.id),
      cameraCode: String(c.camera_code ?? ''),
      name: String(c.name ?? ''),
      officeLocation: String(c.office_location ?? ''),
      building: c.building ?? null,
      floorLabel: c.floor_label ?? null,
      areaLabel: c.area_label ?? null,
      linkedCctvCameraId: c.linked_cctv_camera_id ?? null,
      duplicateStreamWarning: Boolean(c.duplicate_stream_warning),
      workerRunning: Boolean(c.worker_running),
      streamProtocol: String(c.stream_protocol ?? 'rtsp'),
      maskedStreamHint: String(c.masked_stream_hint ?? ''),
      hasCredentials: Boolean(c.has_credentials),
      hasPreview: Boolean(c.has_preview),
      enabled: Boolean(c.enabled),
      monitoringDesired: Boolean(c.monitoring_desired),
      connectionStatus: String(c.connection_status ?? 'offline'),
      workerStatus: String(c.worker_status ?? 'stopped'),
      confidenceThreshold: Number(c.confidence_threshold ?? 0.45),
      frameIntervalSeconds: Number(c.frame_interval_seconds ?? 1.0),
      inputWidth: Number(c.input_width ?? 640),
      detectionCooldownSeconds: Number(c.detection_cooldown_seconds ?? 90),
      reconnectIntervalSeconds: Number(c.reconnect_interval_seconds ?? 10),
      lastConnectedAt: c.last_connected_at ?? null,
      lastHeartbeatAt: c.last_heartbeat_at ?? null,
      lastDetectionAt: c.last_detection_at ?? null,
      lastError: c.last_error ?? null,
      createdAt: String(c.created_at ?? ''),
      updatedAt: String(c.updated_at ?? ''),
    };
  },

  async updateOfficeSecurityCamera(
    cameraId: string,
    input: Partial<OfficeSecurityCameraInput>
  ): Promise<OfficeSecurityCamera> {
    const body: Record<string, any> = {};
    if (input.cameraCode !== undefined) body.camera_code = input.cameraCode;
    if (input.name !== undefined) body.name = input.name;
    if (input.officeLocation !== undefined) body.office_location = input.officeLocation;
    if (input.building !== undefined) body.building = input.building;
    if (input.floorLabel !== undefined) body.floor_label = input.floorLabel;
    if (input.areaLabel !== undefined) body.area_label = input.areaLabel;
    if (input.streamUrl) body.stream_url = input.streamUrl;
    if (input.username !== undefined) body.username = input.username;
    if (input.password !== undefined) body.password = input.password;
    if (input.clearCredentials !== undefined) body.clear_credentials = input.clearCredentials;
    if (input.enabled !== undefined) body.enabled = input.enabled;
    if (input.confidenceThreshold !== undefined) body.confidence_threshold = input.confidenceThreshold;
    if (input.frameIntervalSeconds !== undefined) body.frame_interval_seconds = input.frameIntervalSeconds;
    if (input.inputWidth !== undefined) body.input_width = input.inputWidth;
    if (input.detectionCooldownSeconds !== undefined) {
      body.detection_cooldown_seconds = input.detectionCooldownSeconds;
    }
    if (input.reconnectIntervalSeconds !== undefined) {
      body.reconnect_interval_seconds = input.reconnectIntervalSeconds;
    }
    const c = await apiRequest<Record<string, any>>(
      `/office-security/cameras/${encodeURIComponent(cameraId)}`,
      { method: 'PUT', body: JSON.stringify(body) }
    );
    return {
      id: String(c.id),
      cameraCode: String(c.camera_code ?? ''),
      name: String(c.name ?? ''),
      officeLocation: String(c.office_location ?? ''),
      building: c.building ?? null,
      floorLabel: c.floor_label ?? null,
      areaLabel: c.area_label ?? null,
      linkedCctvCameraId: c.linked_cctv_camera_id ?? null,
      duplicateStreamWarning: Boolean(c.duplicate_stream_warning),
      workerRunning: Boolean(c.worker_running),
      streamProtocol: String(c.stream_protocol ?? 'rtsp'),
      maskedStreamHint: String(c.masked_stream_hint ?? ''),
      hasCredentials: Boolean(c.has_credentials),
      hasPreview: Boolean(c.has_preview),
      enabled: Boolean(c.enabled),
      monitoringDesired: Boolean(c.monitoring_desired),
      connectionStatus: String(c.connection_status ?? 'offline'),
      workerStatus: String(c.worker_status ?? 'stopped'),
      confidenceThreshold: Number(c.confidence_threshold ?? 0.45),
      frameIntervalSeconds: Number(c.frame_interval_seconds ?? 1.0),
      inputWidth: Number(c.input_width ?? 640),
      detectionCooldownSeconds: Number(c.detection_cooldown_seconds ?? 90),
      reconnectIntervalSeconds: Number(c.reconnect_interval_seconds ?? 10),
      lastConnectedAt: c.last_connected_at ?? null,
      lastHeartbeatAt: c.last_heartbeat_at ?? null,
      lastDetectionAt: c.last_detection_at ?? null,
      lastError: c.last_error ?? null,
      createdAt: String(c.created_at ?? ''),
      updatedAt: String(c.updated_at ?? ''),
    };
  },

  async deleteOfficeSecurityCamera(cameraId: string): Promise<void> {
    await apiRequest<void>(`/office-security/cameras/${encodeURIComponent(cameraId)}`, {
      method: 'DELETE',
    });
  },

  async testOfficeSecurityCameraConnection(
    cameraId: string
  ): Promise<OfficeSecurityConnectionTestResult> {
    const res = await apiRequest<Record<string, any>>(
      `/office-security/cameras/${encodeURIComponent(cameraId)}/test-connection`,
      { method: 'POST' }
    );
    return {
      reachable: Boolean(res.reachable),
      latencyMs: Number(res.latency_ms ?? 0),
      width: res.width ?? null,
      height: res.height ?? null,
      message: String(res.message ?? ''),
    };
  },

  async startOfficeSecurityCameraMonitoring(
    cameraId: string
  ): Promise<OfficeSecurityMonitoringActionResult> {
    const res = await apiRequest<Record<string, any>>(
      `/office-security/cameras/${encodeURIComponent(cameraId)}/start`,
      { method: 'POST' }
    );
    return {
      cameraId: String(res.camera_id ?? cameraId),
      action: 'start',
      workerRunning: Boolean(res.worker_running),
      duplicateStreamWarning: Boolean(res.duplicate_stream_warning),
      connectionStatus: String(res.connection_status ?? 'connecting'),
      workerStatus: String(res.worker_status ?? 'starting'),
      message: String(res.message ?? ''),
    };
  },

  async stopOfficeSecurityCameraMonitoring(
    cameraId: string
  ): Promise<OfficeSecurityMonitoringActionResult> {
    const res = await apiRequest<Record<string, any>>(
      `/office-security/cameras/${encodeURIComponent(cameraId)}/stop`,
      { method: 'POST' }
    );
    return {
      cameraId: String(res.camera_id ?? cameraId),
      action: 'stop',
      workerRunning: Boolean(res.worker_running),
      duplicateStreamWarning: Boolean(res.duplicate_stream_warning),
      connectionStatus: String(res.connection_status ?? 'offline'),
      workerStatus: String(res.worker_status ?? 'stopped'),
      message: String(res.message ?? ''),
    };
  },

  async getOfficeSecurityWorkersHealth(): Promise<OfficeSecurityWorkerHealth> {
    const res = await apiRequest<Record<string, any>>('/office-security/workers/health');
    return {
      activeWorkers: Number(res.active_workers ?? 0),
      maxActiveCameras: Number(res.max_active_cameras ?? 4),
      workers: Array.isArray(res.workers) ? res.workers : [],
    };
  },

  async listOfficeSecuritySchedules(): Promise<OfficeSecuritySchedule[]> {
    const dto = await apiRequest<{ total: number; items: Record<string, any>[] }>(
      '/office-security/schedules'
    );
    return (dto.items || []).map((s) => ({
      id: String(s.id),
      name: String(s.name ?? ''),
      officeLocation: s.office_location ?? null,
      openingTime: String(s.opening_time ?? '10:00'),
      closingTime: String(s.closing_time ?? '22:00'),
      restrictedStartTime: String(s.restricted_start_time ?? '22:00'),
      restrictedEndTime: String(s.restricted_end_time ?? '06:00'),
      timezoneName: String(s.timezone_name ?? 'Asia/Kolkata'),
      workingDays: Array.isArray(s.working_days_json) ? s.working_days_json.map(Number) : [],
      holidays: Array.isArray(s.holidays_json) ? s.holidays_json.map(String) : [],
      temporaryExceptions: Array.isArray(s.temporary_exceptions_json)
        ? s.temporary_exceptions_json
        : [],
      manualOverrideMode: (s.manual_override_mode || 'auto') as OfficeSecurityOverrideMode,
      manualOverrideUntil: s.manual_override_until ?? null,
      enabled: Boolean(s.enabled),
      isDefault: Boolean(s.is_default),
      notes: s.notes ?? null,
      createdAt: String(s.created_at ?? ''),
      updatedAt: String(s.updated_at ?? ''),
    }));
  },

  async createOfficeSecuritySchedule(
    input: OfficeSecurityScheduleInput
  ): Promise<OfficeSecuritySchedule> {
    const s = await apiRequest<Record<string, any>>('/office-security/schedules', {
      method: 'POST',
      body: JSON.stringify({
        name: input.name,
        office_location: input.officeLocation || null,
        opening_time: input.openingTime,
        closing_time: input.closingTime,
        restricted_start_time: input.restrictedStartTime,
        restricted_end_time: input.restrictedEndTime,
        timezone_name: input.timezoneName,
        working_days_json: input.workingDays,
        holidays_json: input.holidays,
        temporary_exceptions_json: input.temporaryExceptions,
        enabled: input.enabled,
        is_default: input.isDefault,
        notes: input.notes || null,
      }),
    });
    return {
      id: String(s.id),
      name: String(s.name ?? ''),
      officeLocation: s.office_location ?? null,
      openingTime: String(s.opening_time ?? '10:00'),
      closingTime: String(s.closing_time ?? '22:00'),
      restrictedStartTime: String(s.restricted_start_time ?? '22:00'),
      restrictedEndTime: String(s.restricted_end_time ?? '06:00'),
      timezoneName: String(s.timezone_name ?? 'Asia/Kolkata'),
      workingDays: Array.isArray(s.working_days_json) ? s.working_days_json.map(Number) : [],
      holidays: Array.isArray(s.holidays_json) ? s.holidays_json.map(String) : [],
      temporaryExceptions: Array.isArray(s.temporary_exceptions_json)
        ? s.temporary_exceptions_json
        : [],
      manualOverrideMode: (s.manual_override_mode || 'auto') as OfficeSecurityOverrideMode,
      manualOverrideUntil: s.manual_override_until ?? null,
      enabled: Boolean(s.enabled),
      isDefault: Boolean(s.is_default),
      notes: s.notes ?? null,
      createdAt: String(s.created_at ?? ''),
      updatedAt: String(s.updated_at ?? ''),
    };
  },

  async updateOfficeSecuritySchedule(
    scheduleId: string,
    input: OfficeSecurityScheduleInput
  ): Promise<OfficeSecuritySchedule> {
    const s = await apiRequest<Record<string, any>>(
      `/office-security/schedules/${encodeURIComponent(scheduleId)}`,
      {
        method: 'PUT',
        body: JSON.stringify({
          name: input.name,
          office_location: input.officeLocation || null,
          opening_time: input.openingTime,
          closing_time: input.closingTime,
          restricted_start_time: input.restrictedStartTime,
          restricted_end_time: input.restrictedEndTime,
          timezone_name: input.timezoneName,
          working_days_json: input.workingDays,
          holidays_json: input.holidays,
          temporary_exceptions_json: input.temporaryExceptions,
          enabled: input.enabled,
          is_default: input.isDefault,
          notes: input.notes || null,
        }),
      }
    );
    return {
      id: String(s.id),
      name: String(s.name ?? ''),
      officeLocation: s.office_location ?? null,
      openingTime: String(s.opening_time ?? '10:00'),
      closingTime: String(s.closing_time ?? '22:00'),
      restrictedStartTime: String(s.restricted_start_time ?? '22:00'),
      restrictedEndTime: String(s.restricted_end_time ?? '06:00'),
      timezoneName: String(s.timezone_name ?? 'Asia/Kolkata'),
      workingDays: Array.isArray(s.working_days_json) ? s.working_days_json.map(Number) : [],
      holidays: Array.isArray(s.holidays_json) ? s.holidays_json.map(String) : [],
      temporaryExceptions: Array.isArray(s.temporary_exceptions_json)
        ? s.temporary_exceptions_json
        : [],
      manualOverrideMode: (s.manual_override_mode || 'auto') as OfficeSecurityOverrideMode,
      manualOverrideUntil: s.manual_override_until ?? null,
      enabled: Boolean(s.enabled),
      isDefault: Boolean(s.is_default),
      notes: s.notes ?? null,
      createdAt: String(s.created_at ?? ''),
      updatedAt: String(s.updated_at ?? ''),
    };
  },

  async deleteOfficeSecuritySchedule(scheduleId: string): Promise<void> {
    await apiRequest<void>(`/office-security/schedules/${encodeURIComponent(scheduleId)}`, {
      method: 'DELETE',
    });
  },

  async setOfficeSecurityScheduleOverride(
    scheduleId: string,
    mode: OfficeSecurityOverrideMode,
    until?: string | null,
    notes?: string | null
  ): Promise<OfficeSecuritySchedule> {
    const s = await apiRequest<Record<string, any>>(
      `/office-security/schedules/${encodeURIComponent(scheduleId)}/override`,
      {
        method: 'POST',
        body: JSON.stringify({
          mode,
          until: until || null,
          notes: notes || null,
        }),
      }
    );
    return {
      id: String(s.id),
      name: String(s.name ?? ''),
      officeLocation: s.office_location ?? null,
      openingTime: String(s.opening_time ?? '10:00'),
      closingTime: String(s.closing_time ?? '22:00'),
      restrictedStartTime: String(s.restricted_start_time ?? '22:00'),
      restrictedEndTime: String(s.restricted_end_time ?? '06:00'),
      timezoneName: String(s.timezone_name ?? 'Asia/Kolkata'),
      workingDays: Array.isArray(s.working_days_json) ? s.working_days_json.map(Number) : [],
      holidays: Array.isArray(s.holidays_json) ? s.holidays_json.map(String) : [],
      temporaryExceptions: Array.isArray(s.temporary_exceptions_json)
        ? s.temporary_exceptions_json
        : [],
      manualOverrideMode: (s.manual_override_mode || 'auto') as OfficeSecurityOverrideMode,
      manualOverrideUntil: s.manual_override_until ?? null,
      enabled: Boolean(s.enabled),
      isDefault: Boolean(s.is_default),
      notes: s.notes ?? null,
      createdAt: String(s.created_at ?? ''),
      updatedAt: String(s.updated_at ?? ''),
    };
  },

  async evaluateOfficeSecuritySchedule(input: {
    scheduleId?: string | null;
    timestampIso?: string | null;
  }): Promise<OfficeSecurityModuleStatus['mode']> {
    const mode = await apiRequest<Record<string, any>>('/office-security/schedules/evaluate', {
      method: 'POST',
      body: JSON.stringify({
        schedule_id: input.scheduleId || null,
        timestamp_iso: input.timestampIso || null,
      }),
    });
    return {
      effectiveMode: String(mode.effective_mode ?? 'unknown'),
      monitoringActive: Boolean(mode.monitoring_active),
      isRestrictedHours: Boolean(mode.is_restricted_hours),
      isOfficeOpen: Boolean(mode.is_office_open),
      isHoliday: Boolean(mode.is_holiday),
      isWorkingDay: Boolean(mode.is_working_day),
      overrideSource: mode.override_source ?? null,
      timezoneName: String(mode.timezone_name ?? 'Asia/Kolkata'),
      localTimestampIso: String(mode.local_timestamp_iso ?? ''),
      reason: String(mode.reason ?? ''),
    };
  },

  async listOfficeSecurityZones(cameraId?: string): Promise<OfficeSecurityZone[]> {
    const qs = cameraId ? `?camera_id=${encodeURIComponent(cameraId)}` : '';
    const dto = await apiRequest<{ total: number; items: Record<string, any>[] }>(
      `/office-security/zones${qs}`
    );
    return (dto.items || []).map((z) => ({
      id: String(z.id),
      cameraId: String(z.camera_id),
      name: String(z.name ?? ''),
      zoneType: z.zone_type,
      polygon: Array.isArray(z.polygon_json) ? z.polygon_json : [],
      severity: z.severity,
      loiteringThresholdSeconds: Number(z.loitering_threshold_seconds ?? 60),
      detectEntry: Boolean(z.detect_entry),
      detectExit: Boolean(z.detect_exit),
      restrictedHoursOnly: Boolean(z.restricted_hours_only),
      alertRules: (z.alert_rules_json || {}) as Record<string, any>,
      enabled: Boolean(z.enabled),
      createdAt: String(z.created_at ?? ''),
      updatedAt: String(z.updated_at ?? ''),
    }));
  },

  async createOfficeSecurityZone(input: OfficeSecurityZoneInput): Promise<OfficeSecurityZone> {
    const z = await apiRequest<Record<string, any>>('/office-security/zones', {
      method: 'POST',
      body: JSON.stringify({
        camera_id: input.cameraId,
        name: input.name,
        zone_type: input.zoneType,
        polygon_json: input.polygon,
        severity: input.severity,
        loitering_threshold_seconds: input.loiteringThresholdSeconds,
        detect_entry: input.detectEntry,
        detect_exit: input.detectExit,
        restricted_hours_only: input.restrictedHoursOnly,
        enabled: input.enabled,
      }),
    });
    return {
      id: String(z.id),
      cameraId: String(z.camera_id),
      name: String(z.name ?? ''),
      zoneType: z.zone_type,
      polygon: Array.isArray(z.polygon_json) ? z.polygon_json : [],
      severity: z.severity,
      loiteringThresholdSeconds: Number(z.loitering_threshold_seconds ?? 60),
      detectEntry: Boolean(z.detect_entry),
      detectExit: Boolean(z.detect_exit),
      restrictedHoursOnly: Boolean(z.restricted_hours_only),
      alertRules: (z.alert_rules_json || {}) as Record<string, any>,
      enabled: Boolean(z.enabled),
      createdAt: String(z.created_at ?? ''),
      updatedAt: String(z.updated_at ?? ''),
    };
  },

  async updateOfficeSecurityZone(
    zoneId: string,
    input: Partial<OfficeSecurityZoneInput>
  ): Promise<OfficeSecurityZone> {
    const body: Record<string, any> = {};
    if (input.name !== undefined) body.name = input.name;
    if (input.zoneType !== undefined) body.zone_type = input.zoneType;
    if (input.polygon !== undefined) body.polygon_json = input.polygon;
    if (input.severity !== undefined) body.severity = input.severity;
    if (input.loiteringThresholdSeconds !== undefined) {
      body.loitering_threshold_seconds = input.loiteringThresholdSeconds;
    }
    if (input.detectEntry !== undefined) body.detect_entry = input.detectEntry;
    if (input.detectExit !== undefined) body.detect_exit = input.detectExit;
    if (input.restrictedHoursOnly !== undefined) {
      body.restricted_hours_only = input.restrictedHoursOnly;
    }
    if (input.enabled !== undefined) body.enabled = input.enabled;

    const z = await apiRequest<Record<string, any>>(
      `/office-security/zones/${encodeURIComponent(zoneId)}`,
      { method: 'PUT', body: JSON.stringify(body) }
    );
    return {
      id: String(z.id),
      cameraId: String(z.camera_id),
      name: String(z.name ?? ''),
      zoneType: z.zone_type,
      polygon: Array.isArray(z.polygon_json) ? z.polygon_json : [],
      severity: z.severity,
      loiteringThresholdSeconds: Number(z.loitering_threshold_seconds ?? 60),
      detectEntry: Boolean(z.detect_entry),
      detectExit: Boolean(z.detect_exit),
      restrictedHoursOnly: Boolean(z.restricted_hours_only),
      alertRules: (z.alert_rules_json || {}) as Record<string, any>,
      enabled: Boolean(z.enabled),
      createdAt: String(z.created_at ?? ''),
      updatedAt: String(z.updated_at ?? ''),
    };
  },

  async deleteOfficeSecurityZone(zoneId: string): Promise<void> {
    await apiRequest<void>(`/office-security/zones/${encodeURIComponent(zoneId)}`, {
      method: 'DELETE',
    });
  },

  async listOfficeObjectDetectors(): Promise<ObjectDetectorCatalogItem[]> {
    const items = await apiRequest<Record<string, any>[]>('/office-security/object-detectors');
    return (items || []).map((d) => ({
      backend: String(d.backend ?? ''),
      classVerified: Boolean(d.class_verified),
      available: Boolean(d.available),
      description: String(d.description ?? ''),
    }));
  },

  async listOfficeObjectConfigs(cameraId?: string): Promise<OfficeSecurityObjectConfig[]> {
    const qs = cameraId ? `?camera_id=${encodeURIComponent(cameraId)}` : '';
    const dto = await apiRequest<{ total: number; items: Record<string, any>[] }>(
      `/office-security/object-configs${qs}`
    );
    return (dto.items || []).map((c) => ({
      id: String(c.id),
      cameraId: String(c.camera_id),
      zoneId: String(c.zone_id),
      label: String(c.label ?? ''),
      objectType: String(c.object_type ?? 'laptop'),
      expectedCount: Number(c.expected_count ?? 1),
      detectorBackend: String(c.detector_backend ?? 'baseline_diff_heuristic'),
      baselineSnapshotKey: c.baseline_snapshot_key ?? null,
      baselineCapturedAt: c.baseline_captured_at ?? null,
      baselinePresentThreshold: Number(c.baseline_present_threshold ?? 0.72),
      minBrightness: Number(c.min_brightness ?? 25),
      minBlurScore: Number(c.min_blur_score ?? 15),
      confirmationFrames: Number(c.confirmation_frames ?? 3),
      confirmationSeconds: Number(c.confirmation_seconds ?? 15),
      currentStatus: String(c.current_status ?? 'uninitialized'),
      lastObservedCount: c.last_observed_count ?? null,
      lastEvaluatedAt: c.last_evaluated_at ?? null,
      lastTransitionReason: c.last_transition_reason ?? null,
      enabled: Boolean(c.enabled),
      createdAt: String(c.created_at ?? ''),
      updatedAt: String(c.updated_at ?? ''),
    }));
  },

  async createOfficeObjectConfig(
    input: OfficeSecurityObjectConfigInput
  ): Promise<OfficeSecurityObjectConfig> {
    const c = await apiRequest<Record<string, any>>('/office-security/object-configs', {
      method: 'POST',
      body: JSON.stringify({
        camera_id: input.cameraId,
        zone_id: input.zoneId,
        label: input.label,
        object_type: input.objectType,
        expected_count: input.expectedCount,
        detector_backend: input.detectorBackend,
        baseline_present_threshold: input.baselinePresentThreshold,
        min_brightness: input.minBrightness,
        min_blur_score: input.minBlurScore,
        confirmation_frames: input.confirmationFrames,
        confirmation_seconds: input.confirmationSeconds,
        enabled: input.enabled,
      }),
    });
    return {
      id: String(c.id),
      cameraId: String(c.camera_id),
      zoneId: String(c.zone_id),
      label: String(c.label ?? ''),
      objectType: String(c.object_type ?? 'laptop'),
      expectedCount: Number(c.expected_count ?? 1),
      detectorBackend: String(c.detector_backend ?? 'baseline_diff_heuristic'),
      baselineSnapshotKey: c.baseline_snapshot_key ?? null,
      baselineCapturedAt: c.baseline_captured_at ?? null,
      baselinePresentThreshold: Number(c.baseline_present_threshold ?? 0.72),
      minBrightness: Number(c.min_brightness ?? 25),
      minBlurScore: Number(c.min_blur_score ?? 15),
      confirmationFrames: Number(c.confirmation_frames ?? 3),
      confirmationSeconds: Number(c.confirmation_seconds ?? 15),
      currentStatus: String(c.current_status ?? 'uninitialized'),
      lastObservedCount: c.last_observed_count ?? null,
      lastEvaluatedAt: c.last_evaluated_at ?? null,
      lastTransitionReason: c.last_transition_reason ?? null,
      enabled: Boolean(c.enabled),
      createdAt: String(c.created_at ?? ''),
      updatedAt: String(c.updated_at ?? ''),
    };
  },

  async deleteOfficeObjectConfig(configId: string): Promise<void> {
    await apiRequest<void>(`/office-security/object-configs/${encodeURIComponent(configId)}`, {
      method: 'DELETE',
    });
  },

  async captureOfficeObjectBaseline(configId: string): Promise<CaptureBaselineResult> {
    const r = await apiRequest<Record<string, any>>(
      `/office-security/object-configs/${encodeURIComponent(configId)}/capture-baseline`,
      { method: 'POST' }
    );
    return {
      configId: String(r.config_id ?? configId),
      captured: Boolean(r.captured),
      baselineSnapshotKey: r.baseline_snapshot_key ?? null,
      baselineCapturedAt: r.baseline_captured_at ?? null,
      extractor: String(r.extractor ?? 'unavailable'),
      classVerified: Boolean(r.class_verified),
      brightness: r.brightness ?? null,
      blurScore: r.blur_score ?? null,
      message: String(r.message ?? ''),
    };
  },

  async listOfficeSecurityEvents(filters?: {
    cameraId?: string;
    eventType?: string;
    severity?: string;
    status?: string;
    limit?: number;
    offset?: number;
  }): Promise<{ total: number; items: OfficeSecurityEventSummary[] }> {
    const params = new URLSearchParams();
    if (filters?.cameraId) params.set('camera_id', filters.cameraId);
    if (filters?.eventType) params.set('event_type', filters.eventType);
    if (filters?.severity) params.set('severity', filters.severity);
    if (filters?.status) params.set('status', filters.status);
    if (filters?.limit) params.set('limit', String(filters.limit));
    if (filters?.offset) params.set('offset', String(filters.offset));
    const qs = params.toString() ? `?${params.toString()}` : '';
    const dto = await apiRequest<{ total: number; items: Record<string, any>[] }>(
      `/office-security/events${qs}`
    );
    return {
      total: Number(dto.total ?? 0),
      items: (dto.items || []).map((ev) => ({
        id: String(ev.id),
        cameraId: ev.camera_id ?? null,
        zoneId: ev.zone_id ?? null,
        objectConfigId: ev.object_config_id ?? null,
        eventType: ev.event_type,
        severity: ev.severity,
        confidence: ev.confidence ?? null,
        eventTimestamp: String(ev.event_timestamp ?? ''),
        trackId: ev.track_id ?? null,
        entryTime: ev.entry_time ?? null,
        durationSeconds: ev.duration_seconds ?? null,
        summary: String(ev.summary ?? ''),
        metadata: (ev.metadata_json || {}) as Record<string, any>,
        snapshotObjectKey: ev.snapshot_object_key ?? null,
        videoClipObjectKey: ev.video_clip_object_key ?? null,
        status: ev.status,
        assignedReviewerUserId: ev.assigned_reviewer_user_id ?? null,
        assignedReviewerName: ev.assigned_reviewer_name ?? null,
        reviewNotes: ev.review_notes ?? null,
        acknowledgedAt: ev.acknowledged_at ?? null,
        resolvedAt: ev.resolved_at ?? null,
        updatedByName: ev.updated_by_name ?? null,
        createdAt: ev.created_at ?? undefined,
        updatedAt: ev.updated_at ?? undefined,
      })),
    };
  },

  async getOfficeSecurityEventDetail(eventId: string): Promise<OfficeSecurityEventDetail> {
    const ev = await apiRequest<Record<string, any>>(
      `/office-security/events/${encodeURIComponent(eventId)}`
    );
    return {
      id: String(ev.id),
      cameraId: ev.camera_id ?? null,
      zoneId: ev.zone_id ?? null,
      objectConfigId: ev.object_config_id ?? null,
      eventType: ev.event_type,
      severity: ev.severity,
      confidence: ev.confidence ?? null,
      eventTimestamp: String(ev.event_timestamp ?? ''),
      trackId: ev.track_id ?? null,
      entryTime: ev.entry_time ?? null,
      durationSeconds: ev.duration_seconds ?? null,
      summary: String(ev.summary ?? ''),
      metadata: (ev.metadata_json || {}) as Record<string, any>,
      snapshotObjectKey: ev.snapshot_object_key ?? null,
      videoClipObjectKey: ev.video_clip_object_key ?? null,
      status: ev.status,
      assignedReviewerUserId: ev.assigned_reviewer_user_id ?? null,
      assignedReviewerName: ev.assigned_reviewer_name ?? null,
      reviewNotes: ev.review_notes ?? null,
      acknowledgedAt: ev.acknowledged_at ?? null,
      resolvedAt: ev.resolved_at ?? null,
      updatedByName: ev.updated_by_name ?? null,
      alerts: Array.isArray(ev.alerts)
        ? ev.alerts.map((a: Record<string, any>) => ({
            id: String(a.id),
            eventId: String(a.event_id),
            channel: a.channel,
            recipientMasked: String(a.recipient_masked ?? ''),
            deliveryStatus: String(a.delivery_status ?? ''),
            retryCount: Number(a.retry_count ?? 0),
            maxRetries: Number(a.max_retries ?? 3),
            nextRetryAt: a.next_retry_at ?? null,
            sentAt: a.sent_at ?? null,
            providerMessageId: a.provider_message_id ?? null,
            errorCode: a.error_code ?? null,
            errorDetail: a.error_detail ?? null,
            createdAt: String(a.created_at ?? ''),
            updatedAt: String(a.updated_at ?? ''),
          }))
        : [],
      evidence: Array.isArray(ev.evidence)
        ? ev.evidence.map((e: Record<string, any>) => ({
            id: String(e.id),
            eventId: e.event_id ?? null,
            cameraId: e.camera_id ?? null,
            evidenceType: e.evidence_type,
            contentType: String(e.content_type ?? ''),
            sizeBytes: Number(e.size_bytes ?? 0),
            durationSeconds: e.duration_seconds ?? null,
            sha256Checksum: e.sha256_checksum ?? null,
            retentionExpiresAt: e.retention_expires_at ?? null,
            capturedAt: String(e.captured_at ?? ''),
            downloadCount: Number(e.download_count ?? 0),
            lastDownloadedBy: e.last_downloaded_by ?? null,
            lastDownloadedAt: e.last_downloaded_at ?? null,
          }))
        : [],
    };
  },

  async reviewOfficeSecurityEvent(
    eventId: string,
    action: OfficeSecurityReviewAction,
    reviewNotes?: string
  ): Promise<OfficeSecurityEventSummary> {
    const ev = await apiRequest<Record<string, any>>(
      `/office-security/events/${encodeURIComponent(eventId)}/review`,
      {
        method: 'POST',
        body: JSON.stringify({ action, review_notes: reviewNotes ?? null }),
      }
    );
    return {
      id: String(ev.id),
      cameraId: ev.camera_id ?? null,
      zoneId: ev.zone_id ?? null,
      objectConfigId: ev.object_config_id ?? null,
      eventType: ev.event_type,
      severity: ev.severity,
      confidence: ev.confidence ?? null,
      eventTimestamp: String(ev.event_timestamp ?? ''),
      trackId: ev.track_id ?? null,
      entryTime: ev.entry_time ?? null,
      durationSeconds: ev.duration_seconds ?? null,
      summary: String(ev.summary ?? ''),
      metadata: (ev.metadata_json || {}) as Record<string, any>,
      snapshotObjectKey: ev.snapshot_object_key ?? null,
      videoClipObjectKey: ev.video_clip_object_key ?? null,
      status: ev.status,
      assignedReviewerUserId: ev.assigned_reviewer_user_id ?? null,
      assignedReviewerName: ev.assigned_reviewer_name ?? null,
      reviewNotes: ev.review_notes ?? null,
      acknowledgedAt: ev.acknowledged_at ?? null,
      resolvedAt: ev.resolved_at ?? null,
      updatedByName: ev.updated_by_name ?? null,
      createdAt: ev.created_at ?? undefined,
      updatedAt: ev.updated_at ?? undefined,
    };
  },

  async getOfficeSecurityNotificationStatus(): Promise<
    Record<string, OfficeNotificationChannelStatus>
  > {
    return apiRequest<Record<string, OfficeNotificationChannelStatus>>(
      '/office-security/notifications/status'
    );
  },

  async retryOfficeSecurityAlert(alertId: string): Promise<OfficeSecurityAlertItem> {
    const a = await apiRequest<Record<string, any>>(
      `/office-security/alerts/${encodeURIComponent(alertId)}/retry`,
      { method: 'POST' }
    );
    return {
      id: String(a.id),
      eventId: String(a.event_id),
      channel: a.channel,
      recipientMasked: String(a.recipient_masked ?? ''),
      deliveryStatus: String(a.delivery_status ?? ''),
      retryCount: Number(a.retry_count ?? 0),
      maxRetries: Number(a.max_retries ?? 3),
      nextRetryAt: a.next_retry_at ?? null,
      sentAt: a.sent_at ?? null,
      providerMessageId: a.provider_message_id ?? null,
      errorCode: a.error_code ?? null,
      errorDetail: a.error_detail ?? null,
      createdAt: String(a.created_at ?? ''),
      updatedAt: String(a.updated_at ?? ''),
    };
  },

  async processOfficeSecurityAlertRetries(): Promise<AlertRetrySweepResult> {
    return apiRequest<AlertRetrySweepResult>('/office-security/alerts/process-retries', {
      method: 'POST',
    });
  },

  async listOfficeSecurityEvidence(filters?: {
    cameraId?: string;
    eventId?: string;
    evidenceType?: string;
    limit?: number;
    offset?: number;
  }): Promise<{ total: number; items: OfficeSecurityEvidenceItem[] }> {
    const params = new URLSearchParams();
    if (filters?.cameraId) params.set('camera_id', filters.cameraId);
    if (filters?.eventId) params.set('event_id', filters.eventId);
    if (filters?.evidenceType) params.set('evidence_type', filters.evidenceType);
    if (filters?.limit) params.set('limit', String(filters.limit));
    if (filters?.offset) params.set('offset', String(filters.offset));
    const qs = params.toString() ? `?${params.toString()}` : '';
    const dto = await apiRequest<{ total: number; items: Record<string, any>[] }>(
      `/office-security/evidence${qs}`
    );
    return {
      total: Number(dto.total ?? 0),
      items: (dto.items || []).map((e) => ({
        id: String(e.id),
        eventId: e.event_id ?? null,
        cameraId: e.camera_id ?? null,
        evidenceType: e.evidence_type,
        contentType: String(e.content_type ?? ''),
        sizeBytes: Number(e.size_bytes ?? 0),
        durationSeconds: e.duration_seconds ?? null,
        sha256Checksum: e.sha256_checksum ?? null,
        retentionExpiresAt: e.retention_expires_at ?? null,
        capturedAt: String(e.captured_at ?? ''),
        downloadCount: Number(e.download_count ?? 0),
        lastDownloadedBy: e.last_downloaded_by ?? null,
        lastDownloadedAt: e.last_downloaded_at ?? null,
      })),
    };
  },

  async cleanupExpiredOfficeSecurityEvidence(): Promise<EvidenceRetentionCleanupResult> {
    const r = await apiRequest<Record<string, any>>(
      '/office-security/evidence/retention-cleanup',
      { method: 'POST' }
    );
    return {
      deletedRecords: Number(r.deleted_records ?? 0),
      deletedBlobs: Number(r.deleted_blobs ?? 0),
      storageErrors: Number(r.storage_errors ?? 0),
    };
  },

  async getOfficeSecuritySettings(): Promise<OfficeSecuritySettings> {
    const s = await apiRequest<Record<string, any>>('/office-security/settings');
    return {
      retentionDays: Number(s.retention_days ?? 30),
      enabledChannels: Array.isArray(s.enabled_channels) ? s.enabled_channels : ['in_app'],
      emailRecipients: Array.isArray(s.email_recipients) ? s.email_recipients : [],
      defaultPersonConfidence: Number(s.default_person_confidence ?? 0.45),
      defaultLoiteringSeconds: Number(s.default_loitering_seconds ?? 60),
      defaultCooldownSeconds: Number(s.default_cooldown_seconds ?? 90),
      objectDetectorBackend: String(s.object_detector_backend ?? 'baseline_diff_heuristic'),
      updatedAt: s.updated_at ?? null,
    };
  },

  async updateOfficeSecuritySettings(input: {
    retentionDays: number;
    enabledChannels: string[];
    emailRecipients: string[];
    defaultPersonConfidence: number;
    defaultLoiteringSeconds: number;
    defaultCooldownSeconds: number;
  }): Promise<OfficeSecuritySettings> {
    const s = await apiRequest<Record<string, any>>('/office-security/settings', {
      method: 'PUT',
      body: JSON.stringify({
        retention_days: input.retentionDays,
        enabled_channels: input.enabledChannels,
        email_recipients: input.emailRecipients,
        default_person_confidence: input.defaultPersonConfidence,
        default_loitering_seconds: input.defaultLoiteringSeconds,
        default_cooldown_seconds: input.defaultCooldownSeconds,
      }),
    });
    return {
      retentionDays: Number(s.retention_days ?? 30),
      enabledChannels: Array.isArray(s.enabled_channels) ? s.enabled_channels : ['in_app'],
      emailRecipients: Array.isArray(s.email_recipients) ? s.email_recipients : [],
      defaultPersonConfidence: Number(s.default_person_confidence ?? 0.45),
      defaultLoiteringSeconds: Number(s.default_loitering_seconds ?? 60),
      defaultCooldownSeconds: Number(s.default_cooldown_seconds ?? 90),
      objectDetectorBackend: String(s.object_detector_backend ?? 'baseline_diff_heuristic'),
      updatedAt: s.updated_at ?? null,
    };
  },


  invalidateCache(): void {
    apiRequestCoordinator.invalidateAll();
  },

  withManualRefresh<T>(fn: () => Promise<T>): Promise<T> {
    return runManualRefresh(fn);
  },

  isRateLimited(): boolean {
    return apiRequestCoordinator.isRateLimited();
  },

  getRateLimitCooldownMs(): number {
    return apiRequestCoordinator.getRemainingCooldownMs();
  },

  async resetLocalSettings(): Promise<void> {
    const envDefault = getEnvApiBaseUrl();
    clearSavedApiBaseUrl();
    apiRequestCoordinator.reset();
    try {
      localStorage.removeItem(STORAGE_KEYS.LEGACY_VILLAGES);
    } catch {
      // Ignore storage access issues
    }
    saveToStorage(STORAGE_KEYS.TELEMETRY, INITIAL_TELEMETRY);
    saveToStorage(STORAGE_KEYS.STAFF, INITIAL_STAFF);
    saveToStorage(STORAGE_KEYS.SETTINGS, {
      ...DEFAULT_SETTINGS,
      fastApiBaseUrl: envDefault,
    });
  },
};
