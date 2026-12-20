export type UserRole = "ADMIN" | "MANAGER" | "DRIVER" | "OPERATOR";
export type VehicleStatus = "AVAILABLE" | "ON_TRIP" | "CHARGING" | "MAINTENANCE";
export type DataSource = "SIMULATED" | "DEVICE";
export type SyncState = "LIVE" | "OFFLINE_CACHED";
export type DeliveryPriority = "LOW" | "NORMAL" | "URGENT";
export type DeliveryStatus =
  | "PENDING"
  | "ASSIGNED"
  | "ACCEPTED"
  | "IN_PROGRESS"
  | "COMPLETED"
  | "DELAYED"
  | "CANCELLED";
export type SourceChannel = "DASHBOARD" | "EXTENSION" | "BOT" | "SEED";

export interface User {
  id: number;
  name: string;
  email: string;
  role: UserRole;
  phone?: string | null;
  whatsapp_jid?: string | null;
  telegram_chat_id?: string | null;
  is_active: boolean;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: User;
  ed25519_public_key: string;
  ed25519_key_status: string;
}

export interface Vehicle {
  id: number;
  reg_number: string;
  model: string;
  battery_capacity_kwh: number;
  current_soc_pct: number;
  soh_pct: number;
  base_wh_per_km: number;
  min_reserve_soc_pct: number;
  max_payload_kg: number;
  max_ac_kw: number;
  max_dc_kw: number;
  status: VehicleStatus;
  last_lat?: number | null;
  last_lng?: number | null;
  assigned_driver_id?: number | null;
  last_seen_at?: string | null;
  data_source: DataSource;
  sync_state: SyncState;
}

export interface Delivery {
  id: number;
  order_code: string;
  pickup_address: string;
  pickup_lat: number;
  pickup_lng: number;
  drop_address: string;
  drop_lat: number;
  drop_lng: number;
  distance_km: number;
  est_duration_min: number;
  elevation_gain_m: number;
  payload_kg: number;
  window_start: string;
  window_end: string;
  priority: DeliveryPriority;
  status: DeliveryStatus;
  assigned_vehicle_id?: number | null;
  assigned_driver_id?: number | null;
  source_channel: SourceChannel;
  ml_charge_assessment?: MlChargeGuardEvaluation | null;
}

export interface MlChargeGuardEvaluation {
  id?: number | null;
  vehicle_id?: number | null;
  delivery_id?: number | null;
  trigger_source: string;
  should_delay: boolean;
  decision: string;
  delay_probability: number;
  ml_probability?: number;
  projected_arrival_soc_pct: number;
  estimated_trip_kwh: number;
  target_ready_soc_pct?: number;
  required_charge_kwh?: number;
  recommended_delay_min: number;
  recommended_station?: {
    station_id: number;
    station_name: string;
    charger_type: string;
    charge_kw: number;
    distance_km: number;
    tariff_band: string;
    rate_inr_per_kwh: number;
  } | null;
  top_risk_factors?: string[];
  reason_text: string;
  model_version: string;
  triggered_by?: string;
  is_estimated: boolean;
  created_at?: string | null;
}

export interface MlModelStatus {
  model_version: string;
  algorithm: string;
  delay_threshold: number;
  trained_at: string;
  training_data_source: string;
  is_estimated: boolean;
  estimation_note: string;
  artifact_path: string;
  dataset: {
    total_samples: number;
    synthetic_samples: number;
    db_derived_samples: number;
    delay_positive_count: number;
    approve_negative_count: number;
    train_samples: number;
    test_samples: number;
  };
  metrics: {
    accuracy: number;
    precision: number;
    recall: number;
    f1: number;
    roc_auc: number;
    confusion_matrix: number[][];
  };
  feature_importances: Array<{ feature: string; importance: number }>;
  recent_evaluations: Array<{
    id: number;
    vehicle_id?: number | null;
    reg_number?: string | null;
    delivery_id?: number | null;
    order_code?: string | null;
    trigger_source: string;
    should_delay: boolean;
    decision: string;
    delay_probability: number;
    projected_arrival_soc_pct: number;
    recommended_delay_min: number;
    recommended_station_name?: string | null;
    reason_text: string;
    created_at: string;
  }>;
}

export interface ChargingStation {
  id: number;
  name: string;
  address: string;
  lat: number;
  lng: number;
  total_ports: number;
  available_ports: number;
  charger_type: "AC" | "DC";
  max_power_kw: number;
  site_grid_cap_kw: number;
  tariff_schedule_json: {
    currency?: string;
    bands?: Array<{ label: string; start: string; end: string; rate_inr_per_kwh: number }>;
  };
  status: string;
}

export interface DriverSummary {
  id: number;
  name: string;
  email: string;
  role: UserRole;
  phone?: string | null;
  whatsapp_jid?: string | null;
  telegram_chat_id?: string | null;
  is_active: boolean;
  assigned_vehicle_regs: string[];
  active_deliveries_count: number;
}

export interface ComparisonMetrics {
  total_kwh: number;
  cost_inr: number;
  peak_kw: number;
  missed_windows: number;
  degradation_score: number;
}

export interface OptimizationDelta {
  energy_saved_kwh: number;
  cost_saved_inr: number;
  peak_kw_reduced: number;
  missed_windows_reduced: number;
  degradation_score_reduced: number;
  is_estimated: boolean;
  estimation_note: string;
}

export interface OptimizationRun {
  id: number;
  timestamp: string;
  baseline: ComparisonMetrics;
  optimized: ComparisonMetrics;
  delta: OptimizationDelta;
  is_estimated: boolean;
}

export interface RejectedAlternative {
  vehicle_id: number;
  reg_number: string;
  rejection_reason: string;
  projected_soc_pct?: number | null;
  max_payload_kg: number;
}

export interface Assignment {
  id?: number;
  optimization_run_id?: number;
  delivery_id: number;
  order_code: string;
  vehicle_id: number;
  reg_number: string;
  driver_id?: number | null;
  driver_name?: string | null;
  estimated_kwh: number;
  projected_arrival_soc_pct: number;
  estimated_cost_inr: number;
  degradation_score: number;
  reason_text: string;
  rejected_alternatives_json: RejectedAlternative[];
  is_estimated: boolean;
}

export interface ChargerLoadSlot {
  slot_start: string;
  slot_end: string;
  slot_label: string;
  total_kw: number;
  ac_kw: number;
  dc_kw: number;
  baseline_peak_kw: number;
  site_grid_cap_kw: number;
  station_loads: Record<string, number>;
}

export interface AlertItem {
  id: number;
  severity: "INFO" | "WARNING" | "CRITICAL";
  message: string;
  vehicle_id?: number | null;
  delivery_id?: number | null;
  is_acknowledged: boolean;
  timestamp: string;
}

export interface OfflineCachedVehicle {
  id: number;
  reg_number: string;
  model: string;
  current_soc_pct: number;
  last_seen_at?: string | null;
  data_source: DataSource;
  sync_state: SyncState;
  driver_id?: number | null;
  driver_name?: string | null;
  driver_phone?: string | null;
}

export interface DashboardSummary {
  fleet_counts: {
    total_vehicles: number;
    available: number;
    on_trip: number;
    charging: number;
    maintenance: number;
    offline_cached: number;
    simulated_count: number;
    device_count: number;
  };
  delivery_counts: {
    total: number;
    pending: number;
    assigned: number;
    in_progress: number;
    completed: number;
    delayed: number;
    urgent_pending: number;
  };
  latest_optimization: OptimizationRun | null;
  charger_load_timeline: ChargerLoadSlot[];
  active_alerts: AlertItem[];
  offline_cached_vehicles: OfflineCachedVehicle[];
  latest_assignments: Assignment[];
  data_disclosure: {
    simulated_vehicles: number;
    real_device_vehicles: number;
    estimated_metrics_note: string;
  };
}

export interface ChargingSessionItem {
  id: number;
  vehicle_id: number;
  reg_number: string;
  vehicle_model: string;
  station_id: number;
  station_name: string;
  charger_type: "AC" | "DC";
  site_grid_cap_kw: number;
  port_no: number;
  start_time: string;
  end_time: string;
  start_soc_pct: number;
  target_soc_pct: number;
  planned_kwh: number;
  estimated_kw: number;
  estimated_cost_inr: number;
  charging_strategy: "OFF_PEAK_AC" | "PARTIAL_DC_TOPUP" | "CHARGE_LATE";
  status: "SCHEDULED" | "ACTIVE" | "COMPLETED" | "CANCELLED";
  data_source: DataSource;
  is_estimated: boolean;
}

export interface SyncEventLog {
  id: number;
  idempotency_key: string;
  event_type: string;
  vehicle_id?: number | null;
  reg_number?: string | null;
  driver_id?: number | null;
  driver_name?: string | null;
  delivery_id?: number | null;
  order_code?: string | null;
  payload_json: Record<string, unknown>;
  device_timestamp: string;
  received_at: string;
  was_offline_queued: boolean;
  delivery_mode: "LIVE" | "DELAYED_OFFLINE_SYNC";
  sync_status: "APPLIED" | "DUPLICATE_IGNORED" | "CONFLICT";
}

export interface NotificationLogItem {
  id: number;
  alert_id?: number | null;
  user_id?: number | null;
  user_name?: string | null;
  channel: "DASHBOARD" | "WHATSAPP" | "TELEGRAM";
  recipient?: string | null;
  message: string;
  delivery_status: "PENDING" | "SENT" | "FAILED";
  timestamp: string;
}

export interface RouteMatrixEntry {
  origin_id: string;
  dest_id: string;
  distance_km: number;
  duration_min: number;
  elevation_gain_m: number;
  polyline_json: [number, number][];
  source: string;
}

export interface QrGenerateOut {
  entity_type: string;
  entity_id: string;
  payload: Record<string, unknown>;
  payload_json: string;
  qr_png_base64: string;
  qr_data_uri: string;
  public_key_b64: string;
}

export interface OptimizeRequest {
  disabled_station_ids?: number[];
  peak_tariff_multiplier?: number;
  urgent_delivery_ids?: number[];
}

export interface OptimizeResponse {
  optimization_run: OptimizationRun;
  assignments: Assignment[];
  unserved_deliveries: Array<{ delivery_id: number; order_code: string; reason: string }>;
  charging_sessions: unknown[];
  alerts_created: AlertItem[];
  solver_backend: string;
  weights_used: Record<string, number>;
  is_estimated: boolean;
  estimation_disclaimer: string;
}

export interface MlRangeStatus {
  model_version: string;
  algorithm: string;
  training_data_source: string;
  trained_at: string;
  is_estimated: boolean;
  estimation_note: string;
  sample_size: number;
  train_samples: number;
  test_samples: number;
  metrics: {
    r2: number;
    mae_km: number;
    rmse_km: number;
  };
}

export interface MlRangePredictRequest {
  battery_percentage: number;
  speed_kmph: number;
  passengers?: number;
  load_weight_kg?: number;
  battery_capacity_kwh: number;
  motor_efficiency?: number;
  tire_health_percent?: number;
  battery_health_percent: number;
  road_type: string;
  car_type: string;
  distance_travelled_km?: number;
  energy_consumed_kwh?: number;
  planned_trip_km?: number;
}

export interface MlRangePredictOut {
  predicted_range_km: number;
  confidence_interval: {
    low_km: number;
    high_km: number;
  };
  std_km: number;
  battery_status: string;
  should_delay: boolean;
  reason_text: string;
  model_version?: string;
  model_metrics?: Record<string, number>;
  is_estimated?: boolean;
}

export interface TelemetryAnalyticsOut {
  live_fleet: {
    total_vehicles: number;
    avg_soc_pct: number;
    avg_soh_pct: number;
    critical_count: number;
    warning_count: number;
    healthy_count: number;
    vehicles: Array<{
      id: number;
      reg_number: string;
      model: string;
      driver_name: string;
      soc_pct: number;
      soh_pct: number;
      battery_capacity_kwh: number;
      est_safe_range_km: number;
      status: string;
      data_source: string;
      sync_state: string;
    }>;
  };
  dataset_analytics: {
    data_source: string;
    is_estimated: boolean;
    record_count: number;
    unique_vehicles: number;
    unique_drivers: number;
    avg_battery_pct: number;
    avg_eco_score: number;
    high_risk_trips: number;
    total_overspeed_events: number;
    total_harsh_braking: number;
    total_energy_kwh: number;
    total_trip_cost_inr: number;
    total_maintenance_cost_inr: number;
    avg_cost_per_km_inr: number;
    monthly_trends: Array<{
      month: string;
      energy_kwh: number;
      energy_cost_inr: number;
      maintenance_cost_inr: number;
    }>;
    driver_leaderboard: Array<{
      driver_id: string;
      avg_score: number;
      harsh_braking: number;
      sudden_accel: number;
      overspeed: number;
      avg_speed_kmph: number;
      cost_per_km: number;
      total_cost_inr: number;
      trips: number;
    }>;
    battery_health_sample: Array<{
      vehicle_id: string;
      model: string;
      driver_id: string;
      battery_pct: number;
      health_pct: number;
      temp_c: number;
      voltage_v: number;
      cycles: number;
      charging_status: string;
      battery_alert: boolean;
      maintenance_alert: string;
    }>;
  };
  data_disclosure: string;
}

export interface NearbyVehicleItem {
  id: number;
  reg_number: string;
  model: string;
  status: VehicleStatus;
  driver_name: string;
  current_soc_pct: number;
  soh_pct: number;
  safe_range_km: number;
  max_payload_kg: number;
  lat: number;
  lng: number;
  distance_km: number;
  eta_min: number;
  data_source: DataSource;
  sync_state: SyncState;
}

export interface NearbyStationItem {
  id: number;
  name: string;
  address: string;
  lat: number;
  lng: number;
  charger_type: "AC" | "DC";
  max_power_kw: number;
  available_ports: number;
  total_ports: number;
  status: string;
  tariff_band: string;
  rate_inr_per_kwh: number;
  distance_km: number;
  eta_min: number;
}

export interface NearbyResponse {
  reference: { lat: number; lng: number; radius_km: number };
  nearby_vehicles: NearbyVehicleItem[];
  nearby_stations: NearbyStationItem[];
  nearest_available_ev: NearbyVehicleItem | null;
  nearest_online_station: NearbyStationItem | null;
  is_estimated: boolean;
  calculation_note: string;
}
