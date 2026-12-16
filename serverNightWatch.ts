import express, { Request, Response } from 'express';
import crypto from 'node:crypto';

interface PreviewOfficer {
  id: string;
  name: string;
  badge_number: string;
  role: string;
  forest_range: string;
  district: string;
  latitude: number;
  longitude: number;
  whatsapp_opt_in: boolean;
  sms_opt_in: boolean;
  contact_channel: string;
  duty_status: string;
  on_duty: boolean;
  notification_enabled: boolean;
  is_active: boolean;
  has_whatsapp_phone: boolean;
  whatsapp_phone_masked: string | null;
  created_at: string;
  updated_at: string;
}

interface PreviewSchedule {
  id: string;
  name: string;
  forest_range: string | null;
  division: string;
  start_time: string;
  end_time: string;
  timezone: string;
  days_of_week: number[];
  is_enabled: boolean;
  override_mode: 'automatic' | 'force_on' | 'force_off';
  override_reason: string | null;
  override_until: string | null;
  updated_by: string;
  created_at: string;
  updated_at: string;
}

interface PreviewPolicy {
  id: string;
  name: string;
  forest_range: string | null;
  risk_zone_id: string | null;
  min_severity: 'Low' | 'Medium' | 'High' | 'Critical';
  ack_timeout_minutes: number;
  max_escalation_levels: number;
  primary_officer_id: string | null;
  backup_officer_id: string | null;
  supervisor_officer_id: string | null;
  channels: string[];
  critical_immediate_supervisor: boolean;
  is_enabled: boolean;
  notes: string | null;
  updated_by: string;
  created_at: string;
  updated_at: string;
}

interface PreviewNightAlert {
  id: string;
  title: string;
  message: string;
  severity: 'Critical' | 'High' | 'Medium' | 'Low';
  species: string;
  affected_village: string;
  district: string;
  forest_range: string;
  latitude: number;
  longitude: number;
  triggered_at: string;
  acknowledged: boolean;
  acknowledged_by: string | null;
  acknowledged_at: string | null;
  assigned_officer: string | null;
  assigned_officer_id: string | null;
  assigned_at: string | null;
  assigned_by: string | null;
  response_status: string;
  lifecycle_status: string;
  source_type: 'night_watch';
  risk_score: number;
  is_heuristic_score: boolean;
  scoring_version: string;
  supporting_evidence: Record<string, unknown>;
  resolved_at: string | null;
  resolved_by: string | null;
  resolution_notes: string | null;
  updated_by: string | null;
  created_at: string;
  updated_at: string;
}

interface PreviewDelivery {
  id: string;
  alert_id: string;
  officer_id: string | null;
  recipient_user_id: string | null;
  officer_name: string;
  channel: string;
  provider_name: string;
  routing_basis: string;
  distance_km: number | null;
  status: string;
  attempt_number: number;
  dedup_key: string | null;
  error_code: string | null;
  detail: string | null;
  read_at: string | null;
  attempted_at: string;
  provider_message_id: string | null;
  provider_status: string | null;
  failure_category: string | null;
  escalation_level: number;
  retry_count: number;
  max_retries: number;
  next_retry_at: string | null;
  sent_at: string | null;
  delivered_at: string | null;
  dead_lettered_at: string | null;
  template_name: string | null;
  updated_at: string;
}

interface PreviewEscalation {
  id: string;
  alert_id: string;
  policy_id: string | null;
  from_level: number;
  to_level: number;
  from_officer_id: string | null;
  from_officer_name: string | null;
  to_officer_id: string | null;
  to_officer_name: string | null;
  trigger_type: 'timeout' | 'manual' | 'critical_immediate' | 'fallback_skip_inactive';
  reason: string;
  triggered_by: string | null;
  delivery_attempt_id: string | null;
  idempotency_key: string | null;
  created_at: string;
}

interface PreviewAudit {
  id: string;
  alert_id: string;
  action: string;
  from_status: string | null;
  to_status: string | null;
  actor_name: string;
  actor_role: string | null;
  acted_by_user_id: string | null;
  note: string | null;
  metadata_json: Record<string, unknown> | null;
  created_at: string;
}

export function createNightWatchPreviewRouter() {
  const router = express.Router();
  const nowIso = new Date().toISOString();
  const twentyMinAgo = new Date(Date.now() - 20 * 60 * 1000).toISOString();
  const eightMinAgo = new Date(Date.now() - 8 * 60 * 1000).toISOString();

  const officers: PreviewOfficer[] = [
    {
      id: 'off-nw-1',
      name: 'Arjun Nair',
      badge_number: 'RFO-MAD-101',
      role: 'Range Forest Officer (RFO)',
      forest_range: 'Maddur Range',
      district: 'Bandipur Division',
      latitude: 11.6712,
      longitude: 76.6291,
      whatsapp_opt_in: true,
      sms_opt_in: false,
      contact_channel: 'whatsapp',
      duty_status: 'On Duty',
      on_duty: true,
      notification_enabled: true,
      is_active: true,
      has_whatsapp_phone: true,
      whatsapp_phone_masked: '+91*****4101',
      created_at: nowIso,
      updated_at: nowIso,
    },
    {
      id: 'off-nw-2',
      name: 'Kavya Rao',
      badge_number: 'RRT-MAD-204',
      role: 'RRT Lead',
      forest_range: 'Maddur Range',
      district: 'Bandipur Division',
      latitude: 11.6825,
      longitude: 76.6184,
      whatsapp_opt_in: true,
      sms_opt_in: false,
      contact_channel: 'whatsapp',
      duty_status: 'On Duty',
      on_duty: true,
      notification_enabled: true,
      is_active: true,
      has_whatsapp_phone: true,
      whatsapp_phone_masked: '+91*****7204',
      created_at: nowIso,
      updated_at: nowIso,
    },
    {
      id: 'off-nw-3',
      name: 'Dr. Raghavendra Menon',
      badge_number: 'DFO-BND-001',
      role: 'Divisional Forest Officer (DFO)',
      forest_range: 'Bandipur Core',
      district: 'Bandipur Division',
      latitude: 11.665,
      longitude: 76.631,
      whatsapp_opt_in: true,
      sms_opt_in: true,
      contact_channel: 'whatsapp',
      duty_status: 'On Duty',
      on_duty: true,
      notification_enabled: true,
      is_active: true,
      has_whatsapp_phone: true,
      whatsapp_phone_masked: '+91*****9001',
      created_at: nowIso,
      updated_at: nowIso,
    },
  ];

  const schedules: PreviewSchedule[] = [
    {
      id: 'sched-nw-default',
      name: 'Bandipur Restricted Night Watch',
      forest_range: null,
      division: 'Bandipur Division',
      start_time: '23:00',
      end_time: '06:00',
      timezone: 'Asia/Kolkata',
      days_of_week: [0, 1, 2, 3, 4, 5, 6],
      is_enabled: true,
      override_mode: 'force_on',
      override_reason: 'Preview verification window active',
      override_until: null,
      updated_by: 'System Seed',
      created_at: nowIso,
      updated_at: nowIso,
    },
  ];

  const policies: PreviewPolicy[] = [
    {
      id: 'pol-nw-maddur',
      name: 'Maddur High-Risk Corridor Escalation',
      forest_range: 'Maddur Range',
      risk_zone_id: null,
      min_severity: 'High',
      ack_timeout_minutes: 10,
      max_escalation_levels: 3,
      primary_officer_id: 'off-nw-1',
      backup_officer_id: 'off-nw-2',
      supervisor_officer_id: 'off-nw-3',
      channels: ['in_app', 'whatsapp'],
      critical_immediate_supervisor: true,
      is_enabled: true,
      notes: 'Primary RFO -> Backup RRT Lead -> DFO Supervisor after 10m unacknowledged.',
      updated_by: 'System Seed',
      created_at: nowIso,
      updated_at: nowIso,
    },
  ];

  const alerts: PreviewNightAlert[] = [
    {
      id: 'nw-alert-1',
      title: 'Night Watch Critical: Tiger near Maddur Corridor',
      message:
        'Thermal perimeter camera CAM-MAD-04 detected Bengal Tiger within 180m of Maddur Settlement during restricted night hours.',
      severity: 'Critical',
      species: 'Tiger',
      affected_village: 'Maddur Settlement',
      district: 'Bandipur Division',
      forest_range: 'Maddur Range',
      latitude: 11.6712,
      longitude: 76.6291,
      triggered_at: twentyMinAgo,
      acknowledged: false,
      acknowledged_by: null,
      acknowledged_at: null,
      assigned_officer: 'Arjun Nair',
      assigned_officer_id: 'off-nw-1',
      assigned_at: twentyMinAgo,
      assigned_by: 'Night Watch Engine',
      response_status: 'Pending Dispatch',
      lifecycle_status: 'New',
      source_type: 'night_watch',
      risk_score: 91,
      is_heuristic_score: true,
      scoring_version: 'nw-heuristic-v1',
      supporting_evidence: {
        source_type: 'thermal_camera',
        camera_code: 'CAM-MAD-04',
        confidence: 0.94,
        restricted_window: true,
        zone_sensitivity: 'critical',
        repeat_detections_30m: 2,
      },
      resolved_at: null,
      resolved_by: null,
      resolution_notes: null,
      updated_by: null,
      created_at: twentyMinAgo,
      updated_at: twentyMinAgo,
    },
    {
      id: 'nw-alert-2',
      title: 'Night Watch High: Elephant Herd near Hediyala Solar Fence',
      message:
        'CCTV boundary sensor reported 3 Asian Elephants approaching eastern solar fence gate.',
      severity: 'High',
      species: 'Elephant',
      affected_village: 'Hediyala Fringe',
      district: 'Bandipur Division',
      forest_range: 'Hediyala Range',
      latitude: 11.7042,
      longitude: 76.5948,
      triggered_at: eightMinAgo,
      acknowledged: true,
      acknowledged_by: 'Kavya Rao',
      acknowledged_at: eightMinAgo,
      assigned_officer: 'Kavya Rao',
      assigned_officer_id: 'off-nw-2',
      assigned_at: eightMinAgo,
      assigned_by: 'Night Watch Engine',
      response_status: 'RRT En Route',
      lifecycle_status: 'In Progress',
      source_type: 'night_watch',
      risk_score: 79,
      is_heuristic_score: true,
      scoring_version: 'nw-heuristic-v1',
      supporting_evidence: {
        source_type: 'cctv',
        camera_code: 'CCTV-HED-02',
        confidence: 0.87,
        restricted_window: true,
        zone_sensitivity: 'high',
      },
      resolved_at: null,
      resolved_by: null,
      resolution_notes: null,
      updated_by: 'Kavya Rao',
      created_at: eightMinAgo,
      updated_at: eightMinAgo,
    },
  ];

  const deliveries: PreviewDelivery[] = [
    {
      id: 'del-nw-1',
      alert_id: 'nw-alert-1',
      officer_id: 'off-nw-1',
      recipient_user_id: null,
      officer_name: 'Arjun Nair',
      channel: 'in_app',
      provider_name: 'wicps_in_app',
      routing_basis: 'night_watch_escalation_l0',
      distance_km: 1.4,
      status: 'DELIVERED',
      attempt_number: 1,
      dedup_key: 'nw-alert-1:off-nw-1:in_app:l0',
      error_code: null,
      detail: 'In-app emergency alert recorded for Arjun Nair.',
      read_at: null,
      attempted_at: twentyMinAgo,
      provider_message_id: null,
      provider_status: 'delivered',
      failure_category: null,
      escalation_level: 0,
      retry_count: 0,
      max_retries: 3,
      next_retry_at: null,
      sent_at: twentyMinAgo,
      delivered_at: twentyMinAgo,
      dead_lettered_at: null,
      template_name: null,
      updated_at: twentyMinAgo,
    },
    {
      id: 'del-nw-2',
      alert_id: 'nw-alert-1',
      officer_id: 'off-nw-1',
      recipient_user_id: null,
      officer_name: 'Arjun Nair',
      channel: 'whatsapp',
      provider_name: 'meta_whatsapp_cloud',
      routing_basis: 'night_watch_escalation_l0',
      distance_km: 1.4,
      status: 'SKIPPED_NOT_CONFIGURED',
      attempt_number: 1,
      dedup_key: 'nw-alert-1:off-nw-1:whatsapp:l0',
      error_code: 'WHATSAPP_PROVIDER_DISABLED',
      detail:
        'Meta WhatsApp Cloud API disabled in preview environment (WHATSAPP_PROVIDER_ENABLED=false). No external WhatsApp message sent.',
      read_at: null,
      attempted_at: twentyMinAgo,
      provider_message_id: null,
      provider_status: null,
      failure_category: 'provider_not_configured',
      escalation_level: 0,
      retry_count: 0,
      max_retries: 3,
      next_retry_at: null,
      sent_at: null,
      delivered_at: null,
      dead_lettered_at: null,
      template_name: 'wicps_night_watch_alert',
      updated_at: twentyMinAgo,
    },
  ];

  const escalations: PreviewEscalation[] = [];

  const auditLogs: PreviewAudit[] = [
    {
      id: 'aud-nw-1',
      alert_id: 'nw-alert-1',
      action: 'created',
      from_status: null,
      to_status: 'New',
      actor_name: 'Night Watch Engine',
      actor_role: 'system',
      acted_by_user_id: null,
      note: 'Created from thermal camera detection during active Night Watch window.',
      metadata_json: { source_type: 'night_watch' },
      created_at: twentyMinAgo,
    },
  ];

  const whatsappChannelStatus = () => ({
    channel: 'whatsapp',
    enabled: false,
    configured: false,
    status: 'disabled',
    provider_name: 'meta_whatsapp_cloud',
    detail:
      'Meta WhatsApp Cloud API disabled (set WHATSAPP_PROVIDER_ENABLED=true, WHATSAPP_ACCESS_TOKEN, and WHATSAPP_PHONE_NUMBER_ID to enable real dispatch).',
  });

  const buildStatus = () => {
    const activeSched = schedules.find((s) => s.is_enabled) || schedules[0];
    const unack = alerts.filter(
      (a) => !a.acknowledged && a.lifecycle_status !== 'Resolved' && a.lifecycle_status !== 'Dismissed'
    ).length;
    const escalatedIds = new Set(escalations.map((e) => e.alert_id));
    const failed = deliveries.filter((d) => d.status === 'FAILED' || d.status === 'RETRYING').length;
    const active = activeSched ? activeSched.override_mode !== 'force_off' : false;
    return {
      active,
      mode: activeSched?.override_mode || 'automatic',
      reason: active
        ? `Active schedule '${activeSched?.name || 'Default Night Watch'}' (${activeSched?.start_time || '23:00'}–${activeSched?.end_time || '06:00'}).`
        : 'Night Watch currently in force_off standby.',
      evaluated_at: new Date().toISOString(),
      local_time: '23:40',
      timezone: activeSched?.timezone || 'Asia/Kolkata',
      active_schedule_id: activeSched?.id || null,
      active_schedule_name: activeSched?.name || null,
      window_start_time: activeSched?.start_time || '23:00',
      window_end_time: activeSched?.end_time || '06:00',
      whatsapp_ready: false,
      whatsapp_status: 'disabled',
      whatsapp_detail: whatsappChannelStatus().detail,
      unacknowledged_alerts: unack,
      escalated_alerts: escalatedIds.size,
      failed_deliveries: failed,
    };
  };

  router.get('/animal-intelligence/officers', (_req: Request, res: Response) => {
    return res.json({ total: officers.length, page: 1, page_size: 100, items: officers });
  });

  router.get('/night-watch/status', (_req: Request, res: Response) => {
    return res.json(buildStatus());
  });

  router.get('/night-watch/dashboard', (_req: Request, res: Response) => {
    const st = buildStatus();
    const activeAlerts = alerts.filter(
      (a) => a.lifecycle_status !== 'Resolved' && a.lifecycle_status !== 'Dismissed'
    );
    return res.json({
      status: st,
      active_schedules_count: schedules.filter((s) => s.is_enabled).length,
      monitored_zones_count: 3,
      active_night_alerts_count: activeAlerts.length,
      critical_night_alerts_count: activeAlerts.filter((a) => a.severity === 'Critical').length,
      unacknowledged_night_alerts_count: st.unacknowledged_alerts,
      escalated_night_alerts_count: st.escalated_alerts,
      failed_deliveries_count: st.failed_deliveries,
      sent_whatsapp_count: deliveries.filter(
        (d) =>
          d.channel === 'whatsapp' &&
          (d.status === 'SENT' || d.status === 'DELIVERED' || d.status === 'READ')
      ).length,
      last_24h_events_count: 2,
      whatsapp_provider: whatsappChannelStatus(),
      recent_alerts: alerts,
      recent_events: [
        {
          id: 'nw-ev-1',
          source_type: 'thermal_camera',
          species: 'Tiger',
          confidence: 0.94,
          event_timestamp: twentyMinAgo,
          ingested_at: twentyMinAgo,
          latitude: 11.6712,
          longitude: 76.6291,
          forest_range: 'Maddur Range',
          risk_zone_id: 'rz-maddur-1',
          zone_name: 'Maddur Settlement Corridor',
          processing_status: 'alert_created',
          decision_reason: 'High-priority predator inside critical night zone during restricted hours.',
          risk_score: 91,
          severity: 'Critical',
          alert_id: 'nw-alert-1',
          is_heuristic_score: true,
          scoring_version: 'nw-heuristic-v1',
        },
        {
          id: 'nw-ev-2',
          source_type: 'cctv',
          species: 'Elephant',
          confidence: 0.87,
          event_timestamp: eightMinAgo,
          ingested_at: eightMinAgo,
          latitude: 11.7042,
          longitude: 76.5948,
          forest_range: 'Hediyala Range',
          risk_zone_id: 'rz-hediyala-1',
          zone_name: 'Hediyala Solar Fence Gate',
          processing_status: 'alert_created',
          decision_reason: 'Elephant herd proximity to perimeter fence during night watch window.',
          risk_score: 79,
          severity: 'High',
          alert_id: 'nw-alert-2',
          is_heuristic_score: true,
          scoring_version: 'nw-heuristic-v1',
        },
      ],
    });
  });

  router.get('/night-watch/alerts', (_req: Request, res: Response) => {
    return res.json({ total: alerts.length, page: 1, page_size: 100, items: alerts });
  });

  router.get('/night-watch/alerts/:alertId', (req: Request, res: Response) => {
    const alert = alerts.find((a) => a.id === req.params.alertId);
    if (!alert) return res.status(404).json({ detail: 'Night Watch alert not found.' });
    return res.json({
      alert,
      allowed_transitions: ['Acknowledged', 'In Progress', 'Resolved', 'Dismissed'],
      recommendations: [],
      advisory_notice: 'Heuristic risk scores assist forest officers and require field verification.',
      audit_logs: auditLogs.filter((l) => l.alert_id === alert.id),
      deliveries: deliveries.filter((d) => d.alert_id === alert.id),
      channel_status: [
        {
          channel: 'in_app',
          enabled: true,
          configured: true,
          status: 'ready',
          provider_name: 'wicps_in_app',
          detail: 'In-app alerts operational.',
        },
        whatsappChannelStatus(),
      ],
    });
  });

  router.get('/night-watch/alerts/:alertId/escalations', (req: Request, res: Response) => {
    const items = escalations.filter((e) => e.alert_id === req.params.alertId);
    return res.json({ total: items.length, items });
  });

  router.post('/night-watch/alerts/:alertId/:action', (req: Request, res: Response) => {
    const alert = alerts.find((a) => a.id === req.params.alertId);
    if (!alert) return res.status(404).json({ detail: 'Night Watch alert not found.' });
    const action = req.params.action;
    const remarks = String((req.body || {}).remarks || '').trim() || null;
    const targetOfficerId = (req.body || {}).target_officer_id || null;
    const ts = new Date().toISOString();
    const prevStatus = alert.lifecycle_status;

    if (action === 'acknowledge') {
      alert.acknowledged = true;
      alert.acknowledged_by = 'Forest Commander';
      alert.acknowledged_at = ts;
      if (alert.lifecycle_status === 'New') alert.lifecycle_status = 'Acknowledged';
    } else if (action === 'investigate') {
      alert.acknowledged = true;
      alert.lifecycle_status = 'In Progress';
      alert.response_status = 'RRT En Route';
    } else if (action === 'action-taken') {
      alert.acknowledged = true;
      alert.lifecycle_status = 'In Progress';
      alert.response_status = 'On Scene';
    } else if (action === 'resolve') {
      alert.acknowledged = true;
      alert.lifecycle_status = 'Resolved';
      alert.response_status = 'Area Cleared';
      alert.resolved_at = ts;
      alert.resolved_by = 'Forest Commander';
      alert.resolution_notes = remarks;
    } else if (action === 'escalate') {
      const target =
        officers.find((o) => o.id === targetOfficerId) ||
        officers.find((o) => o.id !== alert.assigned_officer_id) ||
        officers[officers.length - 1];
      const existingLevels = escalations.filter((e) => e.alert_id === alert.id);
      const fromLevel = existingLevels.length;
      const toLevel = fromLevel + 1;
      const fromOfficerName = alert.assigned_officer;
      const fromOfficerId = alert.assigned_officer_id;
      alert.assigned_officer = target.name;
      alert.assigned_officer_id = target.id;
      const delId = `del-${crypto.randomUUID().slice(0, 8)}`;
      deliveries.unshift({
        id: delId,
        alert_id: alert.id,
        officer_id: target.id,
        recipient_user_id: null,
        officer_name: target.name,
        channel: 'in_app',
        provider_name: 'wicps_in_app',
        routing_basis: `night_watch_escalation_l${toLevel}`,
        distance_km: null,
        status: 'DELIVERED',
        attempt_number: 1,
        dedup_key: `${alert.id}:${target.id}:in_app:l${toLevel}`,
        error_code: null,
        detail: `Manual escalation notification delivered in-app to ${target.name}.`,
        read_at: null,
        attempted_at: ts,
        provider_message_id: null,
        provider_status: 'delivered',
        failure_category: null,
        escalation_level: toLevel,
        retry_count: 0,
        max_retries: 3,
        next_retry_at: null,
        sent_at: ts,
        delivered_at: ts,
        dead_lettered_at: null,
        template_name: null,
        updated_at: ts,
      });
      escalations.push({
        id: `esc-${crypto.randomUUID().slice(0, 8)}`,
        alert_id: alert.id,
        policy_id: policies[0]?.id || null,
        from_level: fromLevel,
        to_level: toLevel,
        from_officer_id: fromOfficerId,
        from_officer_name: fromOfficerName,
        to_officer_id: target.id,
        to_officer_name: target.name,
        trigger_type: 'manual',
        reason: remarks || 'Manual supervisor escalation requested from Night Watch console.',
        triggered_by: 'Forest Commander',
        delivery_attempt_id: delId,
        idempotency_key: `${alert.id}:manual:${toLevel}:${ts}`,
        created_at: ts,
      });
    } else {
      return res.status(400).json({ detail: `Unsupported Night Watch action: ${action}` });
    }

    alert.updated_at = ts;
    auditLogs.unshift({
      id: `aud-${crypto.randomUUID().slice(0, 8)}`,
      alert_id: alert.id,
      action: `night_watch_${action.replace('-', '_')}`,
      from_status: prevStatus,
      to_status: alert.lifecycle_status,
      actor_name: 'Forest Commander',
      actor_role: 'admin',
      acted_by_user_id: null,
      note: remarks,
      metadata_json: null,
      created_at: ts,
    });
    return res.json(alert);
  });

  router.get('/night-watch/schedules', (_req: Request, res: Response) => {
    return res.json({ total: schedules.length, items: schedules });
  });

  router.post('/night-watch/schedules', (req: Request, res: Response) => {
    const b = req.body || {};
    const ts = new Date().toISOString();
    const item: PreviewSchedule = {
      id: `sched-${crypto.randomUUID().slice(0, 8)}`,
      name: String(b.name || 'Night Watch Schedule'),
      forest_range: b.forest_range || null,
      division: 'Bandipur Division',
      start_time: String(b.start_time || '23:00'),
      end_time: String(b.end_time || '06:00'),
      timezone: String(b.timezone || 'Asia/Kolkata'),
      days_of_week: Array.isArray(b.days_of_week) ? b.days_of_week : [0, 1, 2, 3, 4, 5, 6],
      is_enabled: b.is_enabled !== false,
      override_mode: b.override_mode || 'automatic',
      override_reason: b.override_reason || null,
      override_until: null,
      updated_by: 'Forest Commander',
      created_at: ts,
      updated_at: ts,
    };
    schedules.unshift(item);
    return res.status(201).json(item);
  });

  router.patch('/night-watch/schedules/:scheduleId', (req: Request, res: Response) => {
    const sched = schedules.find((s) => s.id === req.params.scheduleId);
    if (!sched) return res.status(404).json({ detail: 'Schedule not found.' });
    const b = req.body || {};
    if (b.name !== undefined) sched.name = String(b.name);
    if (b.start_time !== undefined) sched.start_time = String(b.start_time);
    if (b.end_time !== undefined) sched.end_time = String(b.end_time);
    if (b.is_enabled !== undefined) sched.is_enabled = Boolean(b.is_enabled);
    if (b.override_mode !== undefined) sched.override_mode = b.override_mode;
    if (b.override_reason !== undefined) sched.override_reason = b.override_reason;
    sched.updated_at = new Date().toISOString();
    return res.json(sched);
  });

  router.get('/night-watch/zones', (_req: Request, res: Response) => {
    return res.json({ total: 0, items: [] });
  });

  router.get('/night-watch/escalation-policies', (_req: Request, res: Response) => {
    return res.json({ total: policies.length, items: policies });
  });

  router.post('/night-watch/escalation-policies', (req: Request, res: Response) => {
    const b = req.body || {};
    const ts = new Date().toISOString();
    const item: PreviewPolicy = {
      id: `pol-${crypto.randomUUID().slice(0, 8)}`,
      name: String(b.name || 'Escalation Policy'),
      forest_range: b.forest_range || null,
      risk_zone_id: b.risk_zone_id || null,
      min_severity: b.min_severity || 'High',
      ack_timeout_minutes: Number(b.ack_timeout_minutes ?? 10),
      max_escalation_levels: Number(b.max_escalation_levels ?? 3),
      primary_officer_id: b.primary_officer_id || null,
      backup_officer_id: b.backup_officer_id || null,
      supervisor_officer_id: b.supervisor_officer_id || null,
      channels: Array.isArray(b.channels) ? b.channels : ['in_app'],
      critical_immediate_supervisor: Boolean(b.critical_immediate_supervisor),
      is_enabled: b.is_enabled !== false,
      notes: b.notes || null,
      updated_by: 'Forest Commander',
      created_at: ts,
      updated_at: ts,
    };
    policies.unshift(item);
    return res.status(201).json(item);
  });

  router.patch('/night-watch/escalation-policies/:policyId', (req: Request, res: Response) => {
    const pol = policies.find((p) => p.id === req.params.policyId);
    if (!pol) return res.status(404).json({ detail: 'Escalation policy not found.' });
    const b = req.body || {};
    if (b.is_enabled !== undefined) pol.is_enabled = Boolean(b.is_enabled);
    if (b.ack_timeout_minutes !== undefined) pol.ack_timeout_minutes = Number(b.ack_timeout_minutes);
    if (b.max_escalation_levels !== undefined) {
      pol.max_escalation_levels = Number(b.max_escalation_levels);
    }
    pol.updated_at = new Date().toISOString();
    return res.json(pol);
  });

  router.post('/night-watch/escalations/evaluate', (_req: Request, res: Response) => {
    const created: PreviewEscalation[] = [];
    const ts = new Date().toISOString();
    for (const alert of alerts) {
      if (
        alert.acknowledged ||
        alert.lifecycle_status === 'Resolved' ||
        alert.lifecycle_status === 'Dismissed'
      ) {
        continue;
      }
      const existing = escalations.filter((e) => e.alert_id === alert.id);
      if (existing.length >= 2) continue;
      const nextLevel = existing.length + 1;
      const target = officers[Math.min(nextLevel, officers.length - 1)];
      const ev: PreviewEscalation = {
        id: `esc-${crypto.randomUUID().slice(0, 8)}`,
        alert_id: alert.id,
        policy_id: policies[0]?.id || null,
        from_level: existing.length,
        to_level: nextLevel,
        from_officer_id: alert.assigned_officer_id,
        from_officer_name: alert.assigned_officer,
        to_officer_id: target.id,
        to_officer_name: target.name,
        trigger_type: 'timeout',
        reason: `Unacknowledged timeout exceeded (${policies[0]?.ack_timeout_minutes ?? 10}m); escalated to ${target.name}.`,
        triggered_by: 'night_watch_sweeper',
        delivery_attempt_id: null,
        idempotency_key: `${alert.id}:timeout:${nextLevel}`,
        created_at: ts,
      };
      alert.assigned_officer = target.name;
      alert.assigned_officer_id = target.id;
      escalations.push(ev);
      created.push(ev);
    }
    return res.json({
      evaluated_alerts: alerts.length,
      escalated_count: created.length,
      skipped_count: alerts.length - created.length,
      events: created,
    });
  });

  router.get('/night-watch/notifications/status', (_req: Request, res: Response) => {
    return res.json({
      whatsapp: whatsappChannelStatus(),
      in_app: {
        channel: 'in_app',
        enabled: true,
        configured: true,
        status: 'ready',
        provider_name: 'wicps_in_app',
        detail: 'In-app alerts operational for authenticated forest officers.',
      },
      sms: {
        channel: 'sms',
        enabled: false,
        configured: false,
        status: 'disabled',
        provider_name: 'sms_webhook',
        detail: 'SMS provider disabled.',
      },
      auto_dispatch_enabled: true,
      sweeper_enabled: true,
      sweeper_interval_seconds: 60,
      pending_retries: deliveries.filter((d) => d.status === 'RETRYING').length,
      failed_deliveries: deliveries.filter((d) => d.status === 'FAILED').length,
      sent_whatsapp_count: deliveries.filter((d) => d.channel === 'whatsapp' && d.status === 'SENT')
        .length,
      delivered_whatsapp_count: deliveries.filter(
        (d) => d.channel === 'whatsapp' && d.status === 'DELIVERED'
      ).length,
      read_whatsapp_count: deliveries.filter((d) => d.channel === 'whatsapp' && d.status === 'READ')
        .length,
      webhook_verification_configured: false,
      webhook_signature_enforced: false,
      template_name: 'wicps_night_watch_alert',
      api_version: 'v21.0',
    });
  });

  router.get('/night-watch/notifications', (_req: Request, res: Response) => {
    return res.json({ total: deliveries.length, items: deliveries });
  });

  router.post('/night-watch/notifications/:deliveryId/retry', (req: Request, res: Response) => {
    const item = deliveries.find((d) => d.id === req.params.deliveryId);
    if (!item) return res.status(404).json({ detail: 'Delivery attempt not found.' });
    item.retry_count += 1;
    item.attempt_number += 1;
    item.updated_at = new Date().toISOString();
    if (item.channel === 'whatsapp') {
      item.status = 'SKIPPED_NOT_CONFIGURED';
      item.detail =
        'WhatsApp Cloud API credentials are not configured in preview mode. No message fabricated.';
    } else {
      item.status = 'DELIVERED';
      item.delivered_at = item.updated_at;
    }
    return res.json(item);
  });

  router.post('/night-watch/notifications/process-retries', (_req: Request, res: Response) => {
    return res.json({
      processed_count: 0,
      sent_count: 0,
      rescheduled_count: 0,
      dead_lettered_count: 0,
      cancelled_count: 0,
      skipped_count: 0,
    });
  });

  return { router };
}
