import math
import json
import os
import pandas as pd
from flask import Flask, request, jsonify, render_template_string

app = Flask(__name__)

COOLING_TEMPERATURE = 25.0
T_HIGH_TEMP = 60.0
COP = 4.0
HP_RECOVERY_EFFICIENCY = 0.70
HP_CAPACITY_PER_UNIT = 1500.0
CP = 4.186
RHO = 1000.0
BOILER_EFFICIENCY = 0.8  # 기존 열공급 보일러 효율
OPERATING_HOURS_PER_DAY = 24.0
OPERATING_DAYS_PER_YEAR = 365.0
ANNUAL_OPERATING_HOURS = OPERATING_HOURS_PER_DAY * OPERATING_DAYS_PER_YEAR
GRID_EMISSION_FACTOR = 0.4211
PLATE_HX_PRETREAT_POWER_PER_M3 = 0.0822
HP_PRETREAT_POWER_PER_M3 = 0.3952
PLATE_HX_WASTEWATER_PRESSURE_LOSS = 70.0
PLATE_HX_CLEANWATER_PRESSURE_LOSS = 50.0
PLATE_HX_WASTEWATER_PUMP_EFF = 0.5
PLATE_HX_CLEANWATER_PUMP_EFF = 0.5
PLATE_HX_CAPACITY_PER_UNIT = 10.0
PLATE_HX_RECOVERY_EFFICIENCY = 0.503171  # 50.3171%
PLATE_HX_INITIAL_COST_PER_UNIT = 105_000.0
PLATE_HX_REINVESTMENT_INTERVAL_YEARS = 15
PLATE_HX_ANNUAL_OM_PER_UNIT = 4_203.2875
HP_INITIAL_COST_PER_UNIT = 1_908_600.0  # 기존 대비 15배 반영
HP_ANNUAL_OM_PER_UNIT = 3_817.2
PLATE_HX_PRETREATMENT_INITIAL_COST_PER_M3_HR = 2.5  # USD/(m³/hr)
PLATE_HX_PRETREATMENT_COST_PER_M3 = 0.000638363
HP_PRETREATMENT_INITIAL_COST_PER_M3 = 4.5
HP_PRETREATMENT_OM_PER_M3 = 0.0037
INTERNAL_CARBON_PRICE_EUR_PER_TCO2 = 20.0
EMISSION_CHARGE_CNY_PER_TCO2 = 70.78
CNY_TO_USD = 0.15
EUR_TO_USD = 1.18

NAME_COL = "구간 이름"
Q_RAW_COL = "발생 폐수유량 Q_raw (m³/hr)"
Q_TREATED_COL = "처리폐수유량 Q_treated (m³/hr)"
T_COL = "입구 온도 T_in (°C)"
HP_RATIO_COL = "Heat Pump 처리비율 (%)"
HX_RATIO_COL = "Plate-HX 처리비율 (%)"

DEFAULT_CURRENT = [
    ["고온폐수 60", 25.8065, 25.8065, 60.00, 0.00, 100.00],
    ["고온폐수 80", 51.6129, 51.6129, 80.00, 0.00, 100.00],
    ["고온폐수 95", 25.8065, 25.8065, 95.00, 0.00, 100.00],
]
DEFAULT_CHANGED = [
    ["고온폐수 60", 25.8065, 25.8065, 60.00, 50.00, 50.00],
    ["고온폐수 80", 51.6129, 51.6129, 80.00, 50.00, 50.00],
    ["고온폐수 95", 25.8065, 25.8065, 95.00, 50.00, 50.00],
    ["중저온폐수 30", 129.0323, 129.0323, 30.00, 50.00, 0.00],
    ["중저온폐수 40", 51.6129, 51.6129, 40.00, 50.00, 0.00],
    ["중저온폐수 50", 51.6129, 51.6129, 50.00, 50.00, 0.00],
]

def fmt2(value, unit=""):
    if value is None:
        return "계산 불가"
    suffix = f" {unit}" if unit else ""
    return f"{value:,.4f}{suffix}"

def fmt0(value, unit=""):
    if value is None:
        return "계산 불가"
    suffix = f" {unit}" if unit else ""
    return f"{value:,.0f}{suffix}"

def fmt_bcr(value):
    if value is None:
        return "계산 불가"
    return f"{value:,.4f}"

def rows_to_df(rows, label):
    clean_rows = []
    for idx, row in enumerate(rows):
        name = str(row.get("name", "")).strip()
        if not name:
            continue
        try:
            q_raw = float(row.get("q_raw", 0) or 0)
            q_treated = float(row.get("q_treated", 0) or 0)
            temp = float(row.get("temp", 0) or 0)
            hp = float(row.get("hp", 0) or 0)
            hx = float(row.get("hx", 0) or 0)
        except Exception:
            raise ValueError(f"{label} {idx+1}행 숫자 입력값을 확인해주세요.")
        clean_rows.append({
            NAME_COL: name,
            Q_RAW_COL: q_raw,
            Q_TREATED_COL: q_treated,
            T_COL: temp,
            HP_RATIO_COL: hp,
            HX_RATIO_COL: hx,
        })
    if not clean_rows:
        raise ValueError(f"{label}: 유효한 폐수 조건을 최소 1개 이상 입력해주세요.")
    df = pd.DataFrame(clean_rows)
    for _, row in df.iterrows():
        name = row[NAME_COL]
        q_raw = float(row[Q_RAW_COL])
        q_treated = float(row[Q_TREATED_COL])
        hp_ratio = float(row[HP_RATIO_COL])
        hx_ratio = float(row[HX_RATIO_COL])
        if q_treated > q_raw:
            raise ValueError(f"{label} [{name}]: 처리폐수유량({q_treated:.4f} m³/hr)이 발생 폐수유량({q_raw:.4f} m³/hr)보다 큽니다.")
        if hp_ratio + hx_ratio > 100.0:
            raise ValueError(f"{label} [{name}]: Heat Pump {hp_ratio:.4f}% + Plate-HX {hx_ratio:.4f}% = {hp_ratio+hx_ratio:.4f}%입니다. 두 처리비율의 합은 100% 이하여야 합니다.")
    return df

# 수정 Streamlit 계산식을 반영한 계산식
# - Streamlit의 st.session_state["changed_df"] 의존 부분은 Flask에서 base_df로 전달합니다.
# - 중국 ETS 관련 값은 CNY/tCO₂e와 CNY→USD 환율을 사용합니다.
def calculate_scenario(df: pd.DataFrame, base_df: pd.DataFrame, cop: float = COP) -> dict:
    wdf = df.copy()

    wdf["dT"] = (wdf[T_COL] - COOLING_TEMPERATURE).clip(lower=0)
    wdf["Q_hp"] = wdf[Q_TREATED_COL] * wdf[HP_RATIO_COL] / 100.0
    wdf["Q_hx"] = wdf[Q_TREATED_COL] * wdf[HX_RATIO_COL] / 100.0
    wdf["Q_unused"] = wdf[Q_RAW_COL] - wdf["Q_hp"] - wdf["Q_hx"]

    wdf["hp_heat_kj_hr"] = wdf["Q_hp"] * RHO * CP * wdf["dT"]
    wdf["hp_load"] = wdf["hp_heat_kj_hr"] / 3600.0
    wdf["hp_actual"] = wdf["hp_load"] * HP_RECOVERY_EFFICIENCY
    wdf["hx_heat"] = wdf["Q_hx"] / 3600.0 * RHO * CP * wdf["dT"] * PLATE_HX_RECOVERY_EFFICIENCY
    wdf["total_heat"] = wdf["hp_actual"] + wdf["hx_heat"]

    tot_Q_raw = wdf[Q_RAW_COL].sum()
    tot_Q_treated = wdf[Q_TREATED_COL].sum()
    tot_Q_hp = wdf["Q_hp"].sum()
    tot_Q_hx = wdf["Q_hx"].sum()
    tot_Q_unused = wdf["Q_unused"].sum()
    tot_hp_actual = wdf["hp_actual"].sum()
    tot_hx_heat = wdf["hx_heat"].sum()
    tot_heat = wdf["total_heat"].sum()

    n_hp = math.ceil(tot_hp_actual / HP_CAPACITY_PER_UNIT) if tot_hp_actual > 0 else 0
    n_hx = math.ceil(tot_Q_hx / PLATE_HX_CAPACITY_PER_UNIT) if tot_Q_hx > 0 else 0

    hp_power = tot_hp_actual / cop
    ww_pump = 0.0
    cw_pump = 0.0
    if tot_Q_hx > 0:
        ww_pump = PLATE_HX_WASTEWATER_PRESSURE_LOSS * tot_Q_hx / 3600.0 / PLATE_HX_WASTEWATER_PUMP_EFF
        cw_pump = PLATE_HX_CLEANWATER_PRESSURE_LOSS * tot_Q_hx / 3600.0 / PLATE_HX_CLEANWATER_PUMP_EFF
    hx_pump = ww_pump + cw_pump

    hx_pretreat_power = PLATE_HX_PRETREAT_POWER_PER_M3 * tot_Q_hx if tot_Q_hx > 0 else 0.0
    hp_pretreat_power = HP_PRETREAT_POWER_PER_M3 * tot_Q_hp if tot_Q_hp > 0 else 0.0
    total_power = hp_power + hx_pump + hx_pretreat_power + hp_pretreat_power
    annual_power_consumption = total_power * ANNUAL_OPERATING_HOURS

    recovered_energy = tot_heat * ANNUAL_OPERATING_HOURS / BOILER_EFFICIENCY
    net_saving = max(recovered_energy, 0.0)

    # 변경 후 예상값 표의 전체 폐수 조건을 기준으로 회수 전 공정 전체 필요전력량 산정
    base_dt = (base_df[T_COL] - COOLING_TEMPERATURE).clip(lower=0)
    base_heat_power = (base_df[Q_TREATED_COL] / 3600.0 * RHO * CP * base_dt).sum()
    base_annual_required_power = base_heat_power * ANNUAL_OPERATING_HOURS / BOILER_EFFICIENCY

    # 최종 연간 필요전력량 = 회수 전 필요전력량 + 시스템 소비전력 - 순 절약전력
    final_annual_required_power = base_annual_required_power + annual_power_consumption - net_saving

    # 연간 CO₂ 발생량
    annual_co2_emission_t = final_annual_required_power * GRID_EMISSION_FACTOR * 0.001

    # CO₂ 저감량
    co2_kg = net_saving * GRID_EMISSION_FACTOR
    co2_t = co2_kg / 1000.0

    # 내부탄소세 기준 잠재 편익
    internal_carbon_eur = co2_t * INTERNAL_CARBON_PRICE_EUR_PER_TCO2
    internal_carbon_usd = internal_carbon_eur * EUR_TO_USD

    # 중국 ETS 기준 배출권 거래비용: 연간 CO₂ 발생량 × CNY/tCO₂e × USD/CNY
    # 사용자가 수정한 계산 흐름에 맞춰 13,000t 차감 없이 산정합니다.
    emission_charge_CNY = annual_co2_emission_t * EMISSION_CHARGE_CNY_PER_TCO2
    emission_charge_usd = emission_charge_CNY * CNY_TO_USD

    system_co2_kg = annual_power_consumption * GRID_EMISSION_FACTOR
    system_co2_t = system_co2_kg / 1000

    total_benefit = emission_charge_usd  # 내부탄소세는 비화폐 잠재적 편익이므로 총 편익/BCR 계산에서 제외

    hx_equip_init = n_hx * PLATE_HX_INITIAL_COST_PER_UNIT
    hx_equip_om = n_hx * PLATE_HX_ANNUAL_OM_PER_UNIT

    # Plate-HX 전처리 설비비
    # USD/m³ 단가이므로 연간 Plate-HX 처리유량에 곱해 연간 비용으로 산정합니다.
    annual_hx_volume = tot_Q_hx * ANNUAL_OPERATING_HOURS
    hx_pre_init = tot_Q_hx * PLATE_HX_PRETREATMENT_INITIAL_COST_PER_M3_HR if tot_Q_hx > 0 else 0.0
    hx_pre_om = annual_hx_volume * PLATE_HX_PRETREATMENT_COST_PER_M3 if tot_Q_hx > 0 else 0.0

    hx_total_init = hx_equip_init + hx_pre_init
    hx_total_om = hx_equip_om + hx_pre_om

    annual_hp_volume = tot_Q_hp * ANNUAL_OPERATING_HOURS
    hp_equip_init = n_hp * HP_INITIAL_COST_PER_UNIT
    hp_equip_om = n_hp * HP_ANNUAL_OM_PER_UNIT
    hp_pre_init = tot_Q_hp * HP_PRETREATMENT_INITIAL_COST_PER_M3 if tot_Q_hp > 0 else 0.0
    hp_pre_om = annual_hp_volume * HP_PRETREATMENT_OM_PER_M3 if tot_Q_hp > 0 else 0.0
    hp_total_init = hp_equip_init + hp_pre_init
    hp_total_om = hp_equip_om + hp_pre_om

    total_initial_cost = hx_total_init + hp_total_init
    total_annual_om = hx_total_om + hp_total_om
    first_year_cost = total_initial_cost + total_annual_om
    bcr = total_benefit / first_year_cost if first_year_cost > 0 else None

    return {
        "wdf": wdf,
        "tot_Q_raw": tot_Q_raw,
        "tot_Q_treated": tot_Q_treated,
        "tot_Q_hp": tot_Q_hp,
        "tot_Q_hx": tot_Q_hx,
        "tot_Q_unused": tot_Q_unused,
        "tot_hp_actual": tot_hp_actual,
        "tot_hx_heat": tot_hx_heat,
        "tot_heat": tot_heat,
        "n_hp": n_hp,
        "n_hx": n_hx,
        "hp_power": hp_power,
        "ww_pump": ww_pump,
        "cw_pump": cw_pump,
        "hx_pump": hx_pump,
        "total_power": total_power,
        "annual_power_consumption": annual_power_consumption,
        "recovered_energy": recovered_energy,
        "net_saving": net_saving,
        "co2_kg": co2_kg,
        "co2_t": co2_t,
        "internal_carbon_eur": internal_carbon_eur,
        "internal_carbon_usd": internal_carbon_usd,
        "emission_charge_CNY": emission_charge_CNY,
        "emission_charge_usd": emission_charge_usd,
        "total_benefit": total_benefit,
        "hx_equip_init": hx_equip_init,
        "hx_equip_om": hx_equip_om,
        "hx_pre_init": hx_pre_init,
        "hx_pre_om": hx_pre_om,
        "annual_hx_volume": annual_hx_volume if tot_Q_hx > 0 else 0.0,
        "hx_total_init": hx_total_init,
        "hx_total_om": hx_total_om,
        "hp_equip_init": hp_equip_init,
        "hp_equip_om": hp_equip_om,
        "hp_pre_init": hp_pre_init,
        "hp_pre_om": hp_pre_om,
        "hp_total_init": hp_total_init,
        "hp_total_om": hp_total_om,
        "total_annual_om": total_annual_om,
        "first_year_cost": first_year_cost,
        "bcr": bcr,
        "grand_init": total_initial_cost,
        "grand_om": total_annual_om,
        "first_year": first_year_cost,
        "system_co2_t": system_co2_t,
        "cop": cop,
        "base_annual_required_power": base_annual_required_power,
        "final_annual_required_power": final_annual_required_power,
        "annual_co2_emission_t": annual_co2_emission_t,
    }


def get_plate_hx_reinvestment_info(r, project_lifetime):
    """시뮬레이션 기간 중 15년 주기로 Plate-HX 장비 설치비를 재반영합니다."""
    years = [
        year
        for year in range(PLATE_HX_REINVESTMENT_INTERVAL_YEARS, int(project_lifetime) + 1, PLATE_HX_REINVESTMENT_INTERVAL_YEARS)
    ]
    cost_per_event = r.get("hx_equip_init", 0.0)
    total_cost = cost_per_event * len(years)
    return years, cost_per_event, total_cost

def apply_original_postprocess(r_current, r_changed, project_lifetime):
    # 기존 대비 감축 효과는 화면의 계산 세부값 기준과 일치시킨다.
    # = 1. 변경 후 주요 결과 - 현재 폐수조건 계산 세부값 보기
    # 즉, 변경 후 시나리오 회수효과에서 현재 조건 회수효과를 뺀 값이다.
    relative_co2_reduction_t = r_changed["co2_t"] - r_current["co2_t"]

    # 기존 대비 내부탄소세 편익
    relative_internal_carbon_eur = relative_co2_reduction_t * INTERNAL_CARBON_PRICE_EUR_PER_TCO2
    relative_internal_carbon_usd = relative_internal_carbon_eur * EUR_TO_USD

    # 기존/변경 시나리오의 회수효과 기준 중국 ETS 환산금액
    current_total_emission_charge_CNY = r_current["co2_t"] * EMISSION_CHARGE_CNY_PER_TCO2
    current_total_emission_charge_usd = current_total_emission_charge_CNY * CNY_TO_USD
    changed_total_emission_charge_CNY = r_changed["co2_t"] * EMISSION_CHARGE_CNY_PER_TCO2
    changed_total_emission_charge_usd = changed_total_emission_charge_CNY * CNY_TO_USD

    # 기존 대비 배출권 거래비용 절감량
    relative_emission_charge_CNY = changed_total_emission_charge_CNY - current_total_emission_charge_CNY
    relative_emission_charge_usd = changed_total_emission_charge_usd - current_total_emission_charge_usd

    r_changed["relative_co2_reduction_t"] = relative_co2_reduction_t
    r_changed["relative_internal_carbon_eur"] = relative_internal_carbon_eur
    r_changed["relative_internal_carbon_usd"] = relative_internal_carbon_usd
    r_changed["current_total_emission_charge_CNY"] = current_total_emission_charge_CNY
    r_changed["current_total_emission_charge_usd"] = current_total_emission_charge_usd
    r_changed["changed_total_emission_charge_CNY"] = changed_total_emission_charge_CNY
    r_changed["changed_total_emission_charge_usd"] = changed_total_emission_charge_usd
    r_changed["relative_emission_charge_CNY"] = relative_emission_charge_CNY
    r_changed["relative_emission_charge_usd"] = relative_emission_charge_usd

    # 총 편익 = 상대적 배출권 거래비용 절감량만 반영
    # 내부탄소세는 실제 현금성 비용이 아니라 탄소기술 가치 확인용 비화폐 잠재적 편익이므로 B/C 및 그래프 계산에서 제외합니다.
    r_changed["total_benefit"] = relative_emission_charge_usd

    first_year_bcr = r_changed["total_benefit"] / r_changed["first_year_cost"] if r_changed["first_year_cost"] > 0 else None
    excluded_initial_cost = r_changed["hp_equip_init"] + r_changed["hx_equip_init"] + r_changed["hp_pre_init"] + r_changed["hx_pre_init"]
    after_first_year_cost = r_changed["first_year_cost"] - excluded_initial_cost
    after_first_year_bcr = r_changed["total_benefit"] / after_first_year_cost if after_first_year_cost > 0 else None

    reinvestment_years, reinvestment_cost_per_event, reinvestment_total_cost = get_plate_hx_reinvestment_info(r_changed, project_lifetime)

    if first_year_bcr is None:
        bcr = None
    else:
        bcr = 0.0
        for year in range(1, int(project_lifetime) + 1):
            if year == 1:
                yearly_cost = r_changed["first_year_cost"]
            else:
                yearly_cost = after_first_year_cost
                if year in reinvestment_years:
                    yearly_cost += reinvestment_cost_per_event
            if yearly_cost > 0:
                bcr += r_changed["total_benefit"] / yearly_cost

    r_changed["first_year_bcr"] = first_year_bcr
    r_changed["after_first_year_cost"] = after_first_year_cost
    r_changed["after_first_year_bcr"] = after_first_year_bcr
    r_changed["excluded_initial_cost"] = excluded_initial_cost
    r_changed["plate_hx_reinvestment_years"] = reinvestment_years
    r_changed["plate_hx_reinvestment_cost_per_event"] = reinvestment_cost_per_event
    r_changed["plate_hx_reinvestment_total_cost"] = reinvestment_total_cost
    r_changed["bcr"] = bcr
    return r_changed

def detail_rows(wdf):
    rows = []
    for _, row in wdf.iterrows():
        rows.append({
            "구간 이름": row[NAME_COL],
            "발생 폐수유량 (m³/hr)": fmt2(row[Q_RAW_COL]),
            "처리폐수유량 (m³/hr)": fmt2(row[Q_TREATED_COL]),
            "T_in (°C)": fmt2(row[T_COL]),
            "ΔT (°C)": fmt2(row["dT"]),
            "HP 처리유량 (m³/hr)": fmt2(row["Q_hp"]),
            "HX 처리유량 (m³/hr)": fmt2(row["Q_hx"]),
            "HP 실제 회수열량 (kWth)": fmt2(row["hp_actual"]),
            "HX 회수열량 (kWth)": fmt2(row["hx_heat"]),
            "총 회수열량 (kWth)": fmt2(row["total_heat"]),
        })
    return rows

def bcr_chart_rows(r, project_lifetime):
    first_year_bcr = r["total_benefit"] / r["first_year_cost"] if r["first_year_cost"] > 0 else None
    after_first_year_cost = r["first_year_cost"] - (r["hp_equip_init"] + r["hx_equip_init"] + r["hx_pre_init"] + r["hp_pre_init"])
    after_first_year_bcr = r["total_benefit"] / after_first_year_cost if after_first_year_cost > 0 else None
    reinvestment_years = set(r.get("plate_hx_reinvestment_years", []))
    reinvestment_cost_per_event = r.get("plate_hx_reinvestment_cost_per_event", 0.0)
    rows = []
    cumulative_bcr = 0.0
    for year in range(1, int(project_lifetime) + 1):
        if first_year_bcr is None:
            yearly_bcr = None
        elif year == 1:
            yearly_cost = r["first_year_cost"]
            yearly_bcr = r["total_benefit"] / yearly_cost if yearly_cost > 0 else None
        elif after_first_year_bcr is not None:
            yearly_cost = after_first_year_cost + (reinvestment_cost_per_event if year in reinvestment_years else 0.0)
            yearly_bcr = r["total_benefit"] / yearly_cost if yearly_cost > 0 else None
        else:
            yearly_bcr = None
        cumulative_bcr += yearly_bcr or 0.0
        rows.append({"year": year, "bcr": cumulative_bcr, "bcr_fmt": fmt_bcr(cumulative_bcr), "yearly_bcr": yearly_bcr or 0.0})
    return rows

def compute_payload(current_rows, changed_rows, project_lifetime, cop: float = COP):
    current_df = rows_to_df(current_rows, "현재 폐수조건")
    changed_df = rows_to_df(changed_rows, "변경 후 예상값")
    r_current = calculate_scenario(current_df, changed_df, cop)
    r_changed = calculate_scenario(changed_df, changed_df, cop)
    r_changed = apply_original_postprocess(r_current, r_changed, project_lifetime)
    delta_co2 = r_changed["relative_co2_reduction_t"]
    # 기존 대비 추가 절약전력량 = 변경 후 주요 결과 - 현재 폐수조건 계산 세부값
    delta_saving = r_changed["net_saving"] - r_current["net_saving"]
    delta_cost = r_changed["first_year_cost"] - r_current["first_year_cost"]
    reinvestment_years, reinvestment_cost_per_event, reinvestment_total_cost = get_plate_hx_reinvestment_info(r_changed, project_lifetime)
    lifetime_total_cost = r_changed["grand_init"] + r_changed["grand_om"] * project_lifetime + reinvestment_total_cost
    chart_rows = bcr_chart_rows(r_changed, project_lifetime)
    break_even_year = None
    for row in chart_rows:
        if float(row.get("bcr", 0.0)) > 1:
            break_even_year = int(row.get("year", 0))
            break
    if break_even_year is None:
        break_even_title = "경제성 확보 예상 시점: 산정 불가"
        break_even_body = "시뮬레이션기간 내 비용대비 편익이 1을 초과하지 않아, 해당 조건에서는 경제성 확보 시점을 확인하기 어렵습니다."
    else:
        break_even_title = f"경제성 확보 예상 시점: {break_even_year}년차"
        break_even_body = "해당 시점부터 비용대비 편익이 1을 초과하여, 투입 비용 대비 편익이 더 큰 구간으로 해석됩니다."

    total_recovery_flow = r_changed["tot_Q_hp"] + r_changed["tot_Q_hx"]
    hp_share = (r_changed["tot_Q_hp"] / total_recovery_flow * 100.0) if total_recovery_flow > 0 else 0.0
    hx_share = (r_changed["tot_Q_hx"] / total_recovery_flow * 100.0) if total_recovery_flow > 0 else 0.0
    if hp_share >= 60:
        main_method = "Heat Pump 중심 조합"
    elif hx_share >= 60:
        main_method = "Plate-HX 중심 조합"
    else:
        main_method = "Heat Pump + Plate-HX 병행 조합"

    if delta_saving > 0 and delta_co2 > 0 and break_even_year is not None:
        suitability_result = "도입 적합"
        suitability_text = "현재 조건보다 전력 절감량과 CO₂ 저감량이 증가하고, 시뮬레이션 기간 내 비용대비 편익이 1을 초과하여 입력 조건에서는 폐열 회수 기술 도입을 긍정적으로 검토할 수 있습니다."
    elif delta_saving > 0 and delta_co2 > 0:
        suitability_result = "조건부 검토"
        suitability_text = "현재 조건보다 전력 절감량과 CO₂ 저감량은 증가하지만, 시뮬레이션 기간 내 비용대비 편익이 1을 초과하지 않아 설비비, 운전비, 처리비율 조정이 필요합니다."
    else:
        suitability_result = "도입 재검토"
        suitability_text = "현재 조건 대비 전력 절감 또는 CO₂ 저감 효과가 충분하지 않아 입력 조건을 조정한 뒤 다시 검토하는 것이 적절합니다."
    return {
        "main": {
            "tot_heat": fmt2(r_changed["tot_heat"]),
            "annual_power_consumption": fmt0(r_changed["annual_power_consumption"], "kWh/year"),
            "net_saving": fmt0(r_changed["net_saving"]),
            "co2_t": fmt2(r_changed["co2_t"]),
            "first_year_cost": fmt0(r_changed["first_year_cost"], "USD"),
            "bcr": fmt_bcr(r_changed["bcr"]),
        },
        "detail_rows": detail_rows(r_changed["wdf"]),
        "carbon": {
            "internal_carbon_eur": fmt2(r_changed["internal_carbon_eur"], "EUR/year"),
            "internal_carbon_usd": fmt2(r_changed["internal_carbon_usd"], "USD/year"),
            "emission_charge_cny": fmt2(r_changed["emission_charge_CNY"], "CNY/year"),
            "emission_charge_usd": fmt2(r_changed["emission_charge_usd"], "USD/year"),
        },
        "cost": {
            "first_year": fmt0(r_changed["first_year"], "USD"),
            "lifetime_total_cost": fmt0(lifetime_total_cost, "USD"),
            "reinvestment_total_cost": fmt0(reinvestment_total_cost, "USD"),
            "reinvestment_years": ", ".join(map(str, reinvestment_years)) if reinvestment_years else "해당 없음",
        },
        "chart": chart_rows,
        "break_even": {
            "year": break_even_year,
            "title": break_even_title,
            "body": break_even_body,
        },
        "suitability": {
            "main_method": main_method,
            "result": suitability_result,
            "hp_share": f"{hp_share:,.4f} %",
            "hx_share": f"{hx_share:,.4f} %",
            "text": suitability_text,
        },
        "chart_caption": f"1년차 B/C = {fmt_bcr(r_changed['first_year_bcr'])} / 2년차 이후 연간 추가 B/C = {fmt_bcr(r_changed['after_first_year_bcr'])} / 2년차 이후 기본 비용 = {fmt0(r_changed['after_first_year_cost'], 'USD')} / Plate-HX 장비 재설치비는 15년 주기로 반영",
        "benefit_cost": {
            "relative_internal_carbon_usd": fmt2(r_changed["relative_internal_carbon_usd"], "USD/year"),
            "relative_emission_charge_usd": fmt2(r_changed["relative_emission_charge_usd"], "USD/year"),
            "total_benefit": fmt2(r_changed["total_benefit"], "USD/year"),
            "first_year_cost": fmt0(r_changed["first_year_cost"], "USD"),
            "bcr": fmt_bcr(r_changed["bcr"]),
        },
        "delta": {
            "delta_co2": fmt2(delta_co2, "tCO₂/year"),
            "delta_saving": fmt0(delta_saving, "kWh/year"),
            "total_benefit": fmt2(r_changed["total_benefit"], "USD/year"),
            "internal_carbon_benefit": fmt2(r_changed["relative_internal_carbon_usd"], "USD/year"),
            "relative_charge_benefit": fmt2(r_changed["relative_emission_charge_usd"], "USD/year"),
            "delta_cost": fmt0(lifetime_total_cost, "USD"),
            "table": [
                ["순 절약전력량 (kWh/year)", fmt2(r_changed["net_saving"]), f"{delta_saving:+,.4f}"],
                ["CO₂ 저감량 (tCO₂/year)", fmt2(r_changed["co2_t"]), f"{delta_co2:+,.4f}"],
                ["상대적 내부탄소세 편익 (USD/year)", fmt2(r_changed["relative_internal_carbon_usd"]), "-"],
                ["상대적 배출권 거래비용 절감량 (USD/year)", fmt2(r_changed["relative_emission_charge_usd"]), "-"],
                ["총 편익 (USD/year)", fmt2(r_changed["total_benefit"]), "-"],
                ["총 비용 (USD)", fmt2(r_changed["first_year_cost"]), f"{delta_cost:+,.4f}"],
                ["비용대비 편익", fmt_bcr(r_changed["bcr"]), "-"],
            ],
        },
        "current_details": {
            "tot_heat": fmt2(r_current["tot_heat"], "kWth"),
            "net_saving": fmt0(r_current["net_saving"], "kWh/year"),
            "co2_t": fmt2(r_current["co2_t"], "tCO₂/year"),
            "first_year_cost": fmt0(r_current["first_year_cost"], "USD"),
        },
        "assumptions": [
            ["시뮬레이션기간 입력범위", "1~30", "year"],
            ["Heat Pump COP 입력범위", "3.0~6.0", "-"],
            ["냉각기준온도", fmt2(COOLING_TEMPERATURE), "°C"],
            ["고온폐수 분류 기준", f"T_in ≥ {T_HIGH_TEMP:.4f}", "°C"],
            ["물의 비열", fmt2(CP), "kJ/(kg·°C)"],
            ["물의 밀도", fmt2(RHO), "kg/m³"],
            ["기존 열공급 보일러 효율", fmt2(BOILER_EFFICIENCY), "-"],
            ["Heat Pump 열회수효율", fmt2(HP_RECOVERY_EFFICIENCY * 100), "%"],
            ["Heat Pump 1기당 처리 열용량", fmt2(HP_CAPACITY_PER_UNIT), "kWth/unit"],
            ["하루 운전시간", fmt2(OPERATING_HOURS_PER_DAY), "hr/day"],
            ["연간 운전일수", fmt2(OPERATING_DAYS_PER_YEAR), "day/year"],
            ["전력 배출계수", f"{GRID_EMISSION_FACTOR:.3f}", "kgCO₂/kWh"],
            ["Plate-HX 전처리 소비전력 계수", fmt2(PLATE_HX_PRETREAT_POWER_PER_M3), "kWh/m³"],
            ["Heat Pump 전처리 소비전력 계수", fmt2(HP_PRETREAT_POWER_PER_M3), "kWh/m³"],
            ["Plate-HX 폐수관 압력손실", fmt2(PLATE_HX_WASTEWATER_PRESSURE_LOSS), "kPa"],
            ["Plate-HX 상수관 압력손실", fmt2(PLATE_HX_CLEANWATER_PRESSURE_LOSS), "kPa"],
            ["Plate-HX 폐수 펌프 효율", fmt2(PLATE_HX_WASTEWATER_PUMP_EFF), "-"],
            ["Plate-HX 상수 펌프 효율", fmt2(PLATE_HX_CLEANWATER_PUMP_EFF), "-"],
            ["Plate-HX 1기당 처리유량", fmt2(PLATE_HX_CAPACITY_PER_UNIT), "m³/hr/unit"],
            ["Plate-HX 열회수효율", f"{PLATE_HX_RECOVERY_EFFICIENCY * 100:.4f}", "%"],
            ["Plate-HX 장비 초기설치비", fmt2(PLATE_HX_INITIAL_COST_PER_UNIT), "USD/unit"],
            ["Plate-HX 장비 재설치 주기", f"{PLATE_HX_REINVESTMENT_INTERVAL_YEARS}년마다", "-"],
            ["Plate-HX 연간 O&M", fmt2(PLATE_HX_ANNUAL_OM_PER_UNIT), "USD/year/unit"],
            ["Plate-HX 전처리 초기설치비", fmt2(PLATE_HX_PRETREATMENT_INITIAL_COST_PER_M3_HR), "USD/(m³/hr)"],
            ["Plate-HX 전처리 설비 단가", f"{PLATE_HX_PRETREATMENT_COST_PER_M3:.9f}", "USD/m³"],
            ["Heat Pump 장비 초기설치비", fmt2(HP_INITIAL_COST_PER_UNIT), "USD/unit"],
            ["Heat Pump 연간 O&M", fmt2(HP_ANNUAL_OM_PER_UNIT), "USD/year/unit"],
            ["Heat Pump 전처리 초기 단가", fmt2(HP_PRETREATMENT_INITIAL_COST_PER_M3), "USD/(m³/hr)"],
            ["Heat Pump 전처리 O&M 단가", f"{HP_PRETREATMENT_OM_PER_M3:.4f}", "USD/m³"],
            ["내부탄소세", fmt2(INTERNAL_CARBON_PRICE_EUR_PER_TCO2), "EUR/tCO₂"],
            ["중국 ETS 배출권 가격", fmt2(EMISSION_CHARGE_CNY_PER_TCO2), "CNY/tCO₂e"],
            ["CNY → USD 환율", fmt2(CNY_TO_USD), "USD/CNY"],
            ["EUR → USD 환율", fmt2(EUR_TO_USD), "USD/EUR"],
        ],
    }

HTML = r'''
<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>폐수 폐열 회수 계산기</title>
<style>
:root{
  --bg0:#07111f;
  --bg1:#0b1220;
  --panel:#ffffff;
  --panel-soft:#f8fbff;
  --ink:#0f172a;
  --muted:#64748b;
  --line:#dbe5f0;
  --primary:#2563eb;
  --primary2:#06b6d4;
  --accent:#7c3aed;
  --danger:#ef4444;
  --shadow:0 22px 55px rgba(2,8,23,.10);
  --shadow-sm:0 10px 26px rgba(15,23,42,.07);
  --radius:24px;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{
  margin:0;
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Apple SD Gothic Neo,Noto Sans KR,sans-serif;
  color:var(--ink);
  background:
    linear-gradient(180deg,rgba(248,250,252,.96),rgba(241,245,249,.98)),
    radial-gradient(circle at 12% 8%, rgba(59,130,246,.22), transparent 30%),
    radial-gradient(circle at 88% 0%, rgba(14,165,233,.16), transparent 28%);
  min-height:100vh;
}
body:before{
  content:"";position:fixed;inset:0;pointer-events:none;opacity:.45;
  background-image:linear-gradient(rgba(15,23,42,.045) 1px,transparent 1px),linear-gradient(90deg,rgba(15,23,42,.045) 1px,transparent 1px);
  background-size:42px 42px;mask-image:linear-gradient(to bottom,#000,transparent 72%);
}
.wrap{max-width:1360px;margin:0 auto;padding:34px 24px 92px;position:relative;z-index:1}
.splash{
  position:fixed;inset:0;z-index:9999;display:grid;place-items:center;
  background:linear-gradient(135deg,#020617 0%,#0f172a 50%,#082f49 100%);
  animation:splashOut 1.45s ease forwards;
}
.splash-title{
  color:white;font-size:42px;font-weight:950;letter-spacing:-.05em;
  text-shadow:0 20px 60px rgba(56,189,248,.35);
  animation:titleLift 1.25s cubic-bezier(.2,.8,.2,1) forwards;
}
.splash-title span{display:block;margin-top:12px;font-size:13px;letter-spacing:.24em;text-transform:uppercase;color:#93c5fd;text-align:center}
@keyframes splashOut{0%,68%{opacity:1;visibility:visible}100%{opacity:0;visibility:hidden;pointer-events:none}}
@keyframes titleLift{0%{opacity:0;transform:translateY(26px) scale(.96)}45%{opacity:1;transform:translateY(0) scale(1)}100%{opacity:0;transform:translateY(-54px) scale(1.04)}}
@keyframes heroIn{0%{opacity:0;transform:translateY(34px) scale(.985)}100%{opacity:1;transform:translateY(0) scale(1)}}
@keyframes floatGlow{0%,100%{transform:translate3d(0,0,0)}50%{transform:translate3d(-8px,10px,0)}}
.hero{
  position:relative;overflow:hidden;border:1px solid rgba(148,163,184,.20);border-radius:34px;
  padding:50px 48px;color:#fff;
  background:linear-gradient(135deg,#020617 0%,#0f172a 52%,#0c4a6e 100%);
  box-shadow:0 34px 90px rgba(2,6,23,.28);margin-bottom:22px;animation:heroIn .9s cubic-bezier(.2,.8,.2,1) both .18s;
}
.hero:before{content:"";position:absolute;width:560px;height:560px;right:-180px;top:-230px;background:radial-gradient(circle,rgba(56,189,248,.34),transparent 60%);animation:floatGlow 7s ease-in-out infinite}
.hero:after{content:"";position:absolute;left:42px;right:42px;bottom:0;height:1px;background:linear-gradient(90deg,transparent,rgba(125,211,252,.95),transparent)}
.hero h1{position:relative;margin:0 0 14px;font-size:44px;letter-spacing:-.055em;line-height:1.13;font-weight:950}
.hero h1 .headline-kicker{display:inline-flex;align-items:center;gap:8px;margin-bottom:14px;padding:8px 12px;border:1px solid rgba(147,197,253,.34);border-radius:999px;background:rgba(15,23,42,.45);color:#bfdbfe;font-size:12px;letter-spacing:.12em;text-transform:uppercase;font-weight:900}
.hero p{position:relative;margin:0;max-width:890px;color:#dbeafe;line-height:1.75;font-size:16px}
.notice{
  background:rgba(255,255,255,.82);
  backdrop-filter:blur(14px);
  border:1px solid rgba(148,163,184,.32);
  border-radius:22px;
  padding:18px 20px;
  margin:20px 0;
  line-height:1.8;
  box-shadow:var(--shadow-sm);
}
.notice b{color:#0f172a}
.method-note{
  margin:0 0 18px;
  padding:14px 16px;
  border:1px solid rgba(37,99,235,.18);
  border-radius:16px;
  background:linear-gradient(180deg,#f8fbff,#eef6ff);
  color:#334155;
  font-size:14px;
  font-weight:800;
  line-height:1.65;
}
.section{
  background:rgba(255,255,255,.92);
  backdrop-filter:blur(18px);
  border:1px solid rgba(203,213,225,.85);
  border-radius:var(--radius);
  box-shadow:var(--shadow);
  padding:26px;
  margin:20px 0;
}
.section h2{margin:0 0 18px;font-size:23px;letter-spacing:-.03em;font-weight:900;color:#0f172a}
.caption{color:var(--muted);line-height:1.75;font-size:14px}
.subsection-block{margin-top:24px;padding-top:4px}
.subsection-block:first-of-type{margin-top:8px}
.subsection-block h3{margin:0 0 14px;font-size:18px;color:#111827;letter-spacing:-.02em}
.table-wrap{overflow-x:auto;border-radius:18px}
table{width:100%;border-collapse:separate;border-spacing:0;border:1px solid var(--line);border-radius:18px;overflow:hidden;background:#fff;box-shadow:0 1px 0 rgba(15,23,42,.03)}
th{background:#0f172a;color:#f8fafc;padding:12px 10px;font-size:13px;white-space:nowrap;font-weight:800;border-right:1px solid rgba(255,255,255,.08)}
td{padding:10px;border-top:1px solid #edf2f7;text-align:center;font-size:13px;color:#1f2937}
tr:nth-child(even) td{background:#fbfdff}
input{
  width:100%;padding:10px 11px;border:1px solid #cbd5e1;border-radius:12px;text-align:center;background:#fff;color:#0f172a;
  transition:border-color .18s,box-shadow .18s,transform .18s;
}
input:focus{outline:none;border-color:var(--primary);box-shadow:0 0 0 4px rgba(37,99,235,.14);transform:translateY(-1px)}
.scenario-inputs{display:flex;gap:18px;align-items:flex-end;flex-wrap:wrap;margin-top:10px}
.scenario-inputs label{display:flex;flex-direction:column;gap:8px;color:var(--muted);font-weight:800}
.scenario-inputs input{width:190px}
.scenario-panel{position:relative;overflow:hidden}
.scenario-panel:before{content:"";position:absolute;right:-90px;top:-120px;width:280px;height:280px;border-radius:50%;background:radial-gradient(circle,rgba(37,99,235,.12),transparent 65%);pointer-events:none}
.premium-scenario{align-items:stretch}
.year-control{min-width:260px;justify-content:center;background:#fff;border:1px solid #e2e8f0;border-radius:20px;padding:18px;box-shadow:var(--shadow-sm)}
.year-head{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:13px}
.year-head b{font-size:15px;color:#0f172a}
.year-head strong{font-size:34px;line-height:1;font-weight:950;letter-spacing:-.05em;color:#0f172a}
.year-slider{width:100%!important;height:8px;padding:0;border:0;border-radius:999px;background:linear-gradient(90deg,#cbd5e1,#64748b,#0f172a);appearance:none;outline:none;box-shadow:none}
.year-slider::-webkit-slider-thumb{appearance:none;width:22px;height:22px;border-radius:50%;background:#fff;border:4px solid #0f172a;box-shadow:0 8px 20px rgba(15,23,42,.28);cursor:pointer}
.year-slider::-moz-range-thumb{width:18px;height:18px;border-radius:50%;background:#fff;border:4px solid #0f172a;box-shadow:0 8px 20px rgba(15,23,42,.28);cursor:pointer}
.year-number-row{display:flex;align-items:center;gap:10px;margin-top:14px}.year-number-row label{font-size:13px;font-weight:900;color:#475569;white-space:nowrap}.year-number-input{max-width:130px!important;text-align:center;font-weight:900;border:1px solid #cbd5e1;border-radius:12px;padding:10px 12px;background:#fff;color:#0f172a;box-shadow:0 8px 20px rgba(15,23,42,.05)}
.year-scale{display:flex;justify-content:space-between;margin-top:10px;color:#64748b;font-size:12px;font-weight:900}
.year-hint{margin:12px 0 0;color:#64748b;font-size:13px;line-height:1.6}
.cop-control-card{flex:1;min-width:330px;background:linear-gradient(180deg,#0f172a,#111827);border-radius:24px;padding:20px 22px;color:white;box-shadow:0 22px 50px rgba(15,23,42,.20);border:1px solid rgba(148,163,184,.25)}
.cop-head{display:flex;align-items:flex-start;justify-content:space-between;gap:18px;margin-bottom:16px}
.cop-head b{font-size:16px;color:#f8fafc}
.cop-head span{display:block;margin-top:5px;font-size:12px;color:#93c5fd;font-weight:900;letter-spacing:.08em;text-transform:uppercase}
.cop-head strong{font-size:42px;line-height:1;font-weight:950;letter-spacing:-.06em;color:#e0f2fe;text-shadow:0 12px 28px rgba(56,189,248,.25)}
.cop-slider{width:100%!important;height:8px;padding:0;border:0;border-radius:999px;background:linear-gradient(90deg,#38bdf8,#2563eb,#7c3aed);appearance:none;outline:none;box-shadow:none}
.cop-slider::-webkit-slider-thumb{appearance:none;width:24px;height:24px;border-radius:50%;background:#fff;border:4px solid #38bdf8;box-shadow:0 8px 22px rgba(56,189,248,.45);cursor:pointer}
.cop-slider::-moz-range-thumb{width:20px;height:20px;border-radius:50%;background:#fff;border:4px solid #38bdf8;box-shadow:0 8px 22px rgba(56,189,248,.45);cursor:pointer}
.cop-number-row{display:flex;align-items:center;gap:10px;margin-top:14px}.cop-number-row label{font-size:13px;font-weight:900;color:#475569;white-space:nowrap}.cop-number-input{max-width:130px!important;text-align:center;font-weight:900;border:1px solid #cbd5e1;border-radius:12px;padding:10px 12px;background:#fff;color:#0f172a;box-shadow:0 8px 20px rgba(15,23,42,.05)}
.cop-scale{display:flex;justify-content:space-between;margin-top:10px;color:#cbd5e1;font-size:12px;font-weight:900}
.cop-hint{margin:14px 0 0;color:#cbd5e1;font-size:13px;line-height:1.65}
.input-only-card{position:relative;overflow:hidden}
.input-only-card:after{content:"";position:absolute;right:-40px;bottom:-40px;width:150px;height:150px;border-radius:50%;background:rgba(255,255,255,.08);pointer-events:none}
.premium-input-row{display:grid;grid-template-columns:1fr 150px auto;gap:12px;align-items:center;margin-top:18px;padding:14px;border-radius:18px;background:rgba(255,255,255,.72);border:1px solid rgba(148,163,184,.25);box-shadow:inset 0 1px 0 rgba(255,255,255,.75)}
.premium-input-row.dark{background:rgba(15,23,42,.55);border-color:rgba(148,163,184,.28)}
.premium-input-row label{font-size:13px;font-weight:950;color:#0f172a;letter-spacing:-.02em}.premium-input-row.dark label{color:#e0f2fe}
.premium-input-row span{font-size:12px;font-weight:900;color:#64748b}.premium-input-row.dark span{color:#93c5fd}
.premium-number-input{width:100%;height:46px;border-radius:14px;border:1px solid #cbd5e1;background:#fff;text-align:center;font-size:23px;font-weight:950;color:#0f172a;box-shadow:0 10px 28px rgba(15,23,42,.08);outline:none}
.premium-number-input:focus{border-color:#2563eb;box-shadow:0 0 0 4px rgba(37,99,235,.13),0 10px 28px rgba(15,23,42,.10)}
.cop-control-card .premium-number-input{background:#f8fafc;border-color:rgba(56,189,248,.35);color:#0f172a}


/* simplified scenario input cards */
.simple-scenario{display:grid;grid-template-columns:repeat(2,minmax(240px,1fr));gap:16px;align-items:stretch;margin-top:14px}
.simple-input-card{position:relative;border:1px solid #dbe5f0;border-radius:22px;background:linear-gradient(180deg,#ffffff,#fbfdff);box-shadow:0 16px 36px rgba(15,23,42,.08);padding:20px;overflow:hidden}
.simple-input-card:before{content:"";position:absolute;inset:0 0 auto 0;height:4px;background:#0f172a;opacity:.95}
.simple-input-card-dark{background:linear-gradient(180deg,#0f172a,#111827);border-color:rgba(148,163,184,.28);color:#fff;box-shadow:0 18px 46px rgba(15,23,42,.22)}
.simple-input-card-dark:before{background:#38bdf8}
.simple-input-title{font-size:15px;font-weight:950;color:#0f172a;margin-bottom:14px;letter-spacing:-.02em}
.simple-input-card-dark .simple-input-title{color:#eaf6ff}
.simple-input-row{display:flex;align-items:center;gap:12px;max-width:270px;background:#f8fafc;border:1px solid #dbe5f0;border-radius:18px;padding:10px 12px;box-shadow:inset 0 1px 0 rgba(255,255,255,.85)}
.simple-input-card-dark .simple-input-row{background:rgba(255,255,255,.94);border-color:rgba(56,189,248,.25)}
.simple-number-input{height:48px!important;width:130px!important;border:0!important;background:transparent!important;text-align:center!important;font-size:34px!important;font-weight:950!important;letter-spacing:-.05em;color:#0f172a!important;padding:0!important;box-shadow:none!important;appearance:auto!important}
.simple-number-input:focus{outline:none!important;box-shadow:none!important;transform:none!important}
.simple-input-row span{font-size:14px;font-weight:950;color:#64748b;white-space:nowrap}
.simple-input-card p{margin:14px 0 0;color:#64748b;font-size:13px;font-weight:800;line-height:1.6}
.simple-input-card-dark p{color:#cbd5e1}
.compact-caption{margin-top:14px!important}
@media(max-width:900px){.simple-scenario{grid-template-columns:1fr}.simple-input-row{max-width:100%}}

button{border:0;border-radius:14px;padding:11px 16px;font-weight:900;cursor:pointer;transition:transform .18s,box-shadow .18s,background .18s}
button:hover{transform:translateY(-1px)}
.btn-primary{background:#0f172a;color:#fff;font-size:16px;padding:15px 24px;box-shadow:0 14px 30px rgba(15,23,42,.24)}
.btn-primary:hover{background:#1e293b;box-shadow:0 18px 34px rgba(15,23,42,.30)}
.btn-secondary{background:#eef6ff;color:#1e3a8a;border:1px solid #bfdbfe}
.btn-secondary:hover{background:#dbeafe}
.btn-danger{background:#fff1f2;color:#be123c;border:1px solid #fecdd3;padding:8px 11px}
.actions{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:15px}.loading{display:none;color:var(--muted);font-weight:800}
.error{display:none;background:#fff1f2;color:#991b1b;border:1px solid #fecaca;border-radius:16px;padding:15px;margin:18px 0;font-weight:800;box-shadow:var(--shadow-sm)}
#results{display:none;opacity:0;transform:translateY(28px);transition:opacity 1.05s ease, transform 1.05s cubic-bezier(.16,1,.3,1);visibility:hidden}.show{display:block!important;opacity:1!important;transform:translateY(0)!important;visibility:visible!important}
/* calculation reveal animation */
.reveal-item{opacity:0;transform:translateY(20px) scale(.985);filter:blur(5px);will-change:transform,opacity,filter}
.reveal-item.revealed{animation:riseFade 1.05s cubic-bezier(.16,1,.3,1) forwards}
.reveal-focus{box-shadow:0 24px 60px rgba(37,99,235,.16)!important;border-color:#bfdbfe!important}
.reveal-impact-number{display:inline-block;transform-origin:left center}
.reveal-impact-number.revealed{animation:numberPop 1.05s cubic-bezier(.16,1,.3,1) forwards}
@keyframes riseFade{0%{opacity:0;transform:translateY(22px) scale(.985);filter:blur(6px)}60%{opacity:1;filter:blur(0)}100%{opacity:1;transform:translateY(0) scale(1);filter:blur(0)}}
@keyframes numberPop{0%{opacity:.25;transform:translateY(8px) scale(.94)}55%{opacity:1;transform:translateY(0) scale(1.04)}100%{opacity:1;transform:translateY(0) scale(1)}}
.calculating-glow{position:relative;overflow:hidden}
.calculating-glow:after{content:"";position:absolute;inset:0;background:linear-gradient(90deg,transparent,rgba(37,99,235,.10),transparent);transform:translateX(-100%);animation:scanGlow 1.25s ease-out 1;pointer-events:none}
@keyframes scanGlow{to{transform:translateX(100%)}}

.result-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}.result-grid.two-only{grid-template-columns:repeat(2,1fr);max-width:780px}.two{display:grid;grid-template-columns:repeat(2,1fr);gap:16px}.five{display:grid;grid-template-columns:repeat(5,1fr);gap:12px}.one-metric{max-width:360px}
.metric{
  position:relative;
  background:linear-gradient(180deg,#ffffff 0%,#fbfdff 100%);
  border:1px solid #e2e8f0;
  border-radius:20px;
  padding:20px;
  box-shadow:var(--shadow-sm);
  overflow:hidden;
}
.metric:before{content:"";position:absolute;left:0;top:0;width:100%;height:3px;background:linear-gradient(90deg,var(--primary),var(--primary2));opacity:.85}
.metric{transition:transform .18s ease, box-shadow .18s ease}.metric:hover{transform:translateY(-3px);box-shadow:0 18px 42px rgba(15,23,42,.12)}
.metric .label{font-size:14px;color:var(--muted);margin-bottom:9px;font-weight:800}.metric .value{font-size:25px;font-weight:950;letter-spacing:-.03em;color:#0f172a}.metric.big{grid-column:span 3}.metric.big .value{font-size:31px}.money-usd{font-size:29px}.money-eur{margin-top:7px;color:var(--muted);font-size:13px;font-weight:800}.cost-green{color:#0f172a!important;font-weight:950}.subunit{display:block;margin-top:7px;font-size:12px;color:var(--muted);font-weight:900;letter-spacing:.04em}.subunit-inline{display:block;margin-top:3px;font-size:12px;color:var(--muted);font-weight:800}.three-highlight .metric .value{font-size:31px}
.delta-columns{display:grid;grid-template-columns:repeat(3,1fr);gap:18px}.impact-section{background:linear-gradient(180deg,#ffffff 0%,#f8fbff 100%);border-color:#cbd5e1}.impact-section h2{display:flex;align-items:center;gap:10px}.impact-section h2:before{content:"";width:10px;height:10px;border-radius:999px;background:#2563eb;box-shadow:0 0 0 8px rgba(37,99,235,.10)}.delta-group{position:relative;background:#fff;border:1px solid #dbe5f0;border-radius:24px;padding:18px;box-shadow:0 18px 44px rgba(15,23,42,.08);overflow:hidden}.delta-group:before{content:"";position:absolute;inset:0 0 auto 0;height:4px;background:#0f172a}.delta-group-title{font-size:14px;font-weight:950;color:#0f172a;margin-bottom:13px;letter-spacing:-.02em}.delta-group .metric{box-shadow:none;margin-bottom:12px;border-color:#e5e7eb;background:linear-gradient(180deg,#fff,#fbfdff)}.delta-group .metric:last-child{margin-bottom:0}.delta-group .metric:before{display:none}.delta-group .metric .value{font-size:28px;font-weight:950;letter-spacing:-.045em;color:#0f172a}.delta-group .metric:first-of-type .value{font-size:32px}.impact-number{font-variant-numeric:tabular-nums;line-height:1.05;text-shadow:0 10px 30px rgba(37,99,235,.10)}
.chart-box{border:1px solid #dbe5f0;border-radius:22px;padding:20px;background:#fff;overflow-x:auto;box-shadow:inset 0 0 0 1px rgba(255,255,255,.5)}.chart-svg{width:100%;min-width:760px;height:330px}.line-path{fill:none;stroke:#2563eb;stroke-width:4}.dot{fill:#06b6d4;stroke:#fff;stroke-width:2}.axis{stroke:#cbd5e1}.gridline{stroke:#eaf0f7}.svg-label{font-size:12px;fill:#1e293b;font-weight:900}.svg-year{font-size:12px;fill:#64748b;font-weight:800}.breakeven-card{margin-top:16px;border:1px solid #dbeafe;background:linear-gradient(180deg,#f8fbff,#ffffff);border-radius:18px;padding:18px 20px;box-shadow:0 14px 34px rgba(37,99,235,.08)}.breakeven-title{font-size:18px;font-weight:950;color:#0f172a;margin-bottom:6px;letter-spacing:-.03em}.breakeven-body{font-size:14px;font-weight:700;color:#64748b;line-height:1.65}
.accordion{border:1px solid #dbe5f0;border-radius:18px;overflow:hidden;background:#fff;box-shadow:var(--shadow-sm)}.accordion summary{padding:17px 18px;background:#f8fafc;font-weight:950;cursor:pointer;list-style:none}.accordion summary::-webkit-details-marker{display:none}.accordion summary:after{content:"＋";float:right;color:#64748b}.accordion[open] summary:after{content:"－"}.accordion .inside{padding:18px}.detail-toggle{margin-top:18px}.scenario-detail-section>.accordion{margin-top:22px}.scenario-subsection{margin-top:24px;padding-top:22px;border-top:1px solid #e2e8f0}.scenario-subsection h3{margin:0 0 14px;font-size:20px;font-weight:950;color:#0f172a;letter-spacing:-.03em}
@media(max-width:980px){.wrap{padding:22px 14px 70px}.hero{padding:30px 24px}.hero h1{font-size:29px}.result-grid,.two,.five,.delta-columns{grid-template-columns:1fr}.metric.big{grid-column:span 1}.section{padding:20px}.one-metric{max-width:none}}
</style></head><body><div class="wrap">
<div class="splash"><div class="splash-title">Waste Heat Recovery<span>carbon · energy · cost model</span></div></div>
<div class="hero"><h1><span class="headline-kicker">ESG Simulation Model</span><br>폐수 폐열 회수 평가 모델</h1><p>현재 폐수조건과 변경 후 예상 폐수조건을 입력하면 열회수량, 전력 절감, CO₂ 감축, 비용대비 편익을 한 화면에서 계산합니다.</p></div>
<div class="notice concept-note">폐열 회수는 공정에서 버려지는 열을 다시 활용하여 에너지 사용량을 줄이는 방식입니다. Heat Pump는 고온폐수뿐만 아니라 중·저온폐수의 열도 회수하여 더 높은 온도의 유용한 열로 전환할 수 있는 장치입니다. 반면 Plate-HX는 폐수와 깨끗한 물 사이에서 직접 열을 교환하는 장치로, 주로 온도 차가 충분한 고온폐수의 폐열 회수에 적합합니다.</div>
<div class="notice"><b>📌 모델 적용 범위 및 기준</b><br>탄소배출량 및 비용 산정 기준은 <b>H&M 공급망 내 중국 푸젠성 소재 섬유 염색·가공 협력공장</b>을 가정하여 설정하였습니다.</div>
<div id="errorBox" class="error"></div>
<form id="modelForm">
<div class="section scenario-panel"><h2>시나리오 입력값</h2>
<div class="scenario-inputs simple-scenario">
  <div class="simple-input-card">
    <div class="simple-input-title">시뮬레이션기간</div>
    <div class="simple-input-row">
      <input id="projectLifetimeNumber" class="simple-number-input" type="number" min="1" max="30" step="1" value="30" oninput="updateYearDisplay(this.value)">
      <span>년</span>
    </div>
    <p>시뮬레이션기간은 1~30년 범위에서 조정됩니다.</p>
  </div>
  <div class="simple-input-card">
    <div class="simple-input-title">Heat Pump COP</div>
    <div class="simple-input-row">
      <input id="copNumber" class="simple-number-input" type="number" min="3" max="6" step="0.1" value="4.0" oninput="updateCopDisplay(this.value)">
      <span>COP</span>
    </div>
    <p>COP는 3.0~6.0 범위에서 조정되며, Heat Pump의 기기 고유 성능값입니다.</p>
  </div>
</div>
<p class="caption compact-caption">연간 운전시간은 24 hr/day × 365 day/year로 고정합니다.</p>

<div class="scenario-subsection"><h3>현재 폐수조건 입력</h3><div class="table-wrap"><table id="currentTable"><thead><tr><th>구간 이름</th><th>발생 폐수유량 (m³/hr)</th><th>처리폐수유량 (m³/hr)</th><th>입구온도 T_in (°C)</th><th>Heat Pump 처리비율 (%)</th><th>Plate-HX 처리비율 (%)</th><th>삭제</th></tr></thead><tbody></tbody></table></div><div class="actions"><button type="button" class="btn-secondary" onclick="addRow('current')">➕ 현재 유량구간 추가</button><button type="button" class="btn-secondary" onclick="resetRows('current')">예시값으로 초기화</button></div></div>

<div class="scenario-subsection"><h3>변경 후 예상값 입력</h3><div class="table-wrap"><table id="changedTable"><thead><tr><th>구간 이름</th><th>발생 폐수유량 (m³/hr)</th><th>처리폐수유량 (m³/hr)</th><th>입구온도 T_in (°C)</th><th>Heat Pump 처리비율 (%)</th><th>Plate-HX 처리비율 (%)</th><th>삭제</th></tr></thead><tbody></tbody></table></div><div class="actions"><button type="button" class="btn-secondary" onclick="addRow('changed')">➕ 변경 유량구간 추가</button><button type="button" class="btn-secondary" onclick="resetRows('changed')">예시값으로 초기화</button></div><div class="actions"><button type="submit" class="btn-primary">계산하기</button><span id="loading" class="loading">계산 중...</span></div></div>
</div>
</form>
<div id="results">
<div class="section impact-section"><h2>기존 대비 감축 효과</h2><p class="caption">변경 후 주요 결과 − 현재 폐수조건 계산 세부값</p><div class="delta-columns"><div class="delta-group"><div class="delta-group-title">CO₂·전력 저감</div><div class="metric"><div class="label">기존 대비 추가 CO₂ 저감량</div><div id="deltaCo2" class="value impact-number"></div></div><div class="metric"><div class="label">기존 대비 추가 절약전력량</div><div id="deltaSaving" class="value impact-number"></div></div></div><div class="delta-group"><div class="delta-group-title">탄소비용 편익</div><div class="metric"><div class="label">기존 대비 내부탄소세 편익</div><div id="deltaInternal" class="value impact-number"></div></div><div class="metric"><div class="label">기존 대비 배출권 거래비용 절감량</div><div id="deltaCharge" class="value impact-number"></div></div></div><div class="delta-group"><div class="delta-group-title">비용·편익</div><div class="metric"><div class="label">기존 대비 총 편익</div><div id="deltaBenefit" class="value impact-number"></div></div><div class="metric"><div class="label">총 비용 <span class="subunit-inline">(시뮬레이션기간 동안)</span></div><div id="deltaCost" class="value impact-number"></div></div></div></div></div>
<div class="section"><h2>시뮬레이션기간별 비용대비 편익</h2><div class="chart-box"><svg id="bcrChart" class="chart-svg" viewBox="0 0 900 330" preserveAspectRatio="none"></svg></div><div class="breakeven-card"><div id="breakEvenTitle" class="breakeven-title">경제성 확보 예상 시점</div><div id="breakEvenBody" class="breakeven-body">계산 후 결과가 표시됩니다.</div></div><details class="accordion" style="margin-top:16px"><summary>시뮬레이션기간별 비용대비 편익 표 보기</summary><div class="inside"><div class="table-wrap"><table id="chartTable"><thead><tr><th>시뮬레이션 연도</th><th>비용대비 편익</th></tr></thead><tbody></tbody></table></div></div></details><p id="chartCaption" class="caption"></p></div>
<div class="section"><h2>적합성 판단</h2><div class="notice" style="margin-top:0"><b id="suitabilityHeadline">계산 후 결과가 표시됩니다.</b><br><span id="suitabilityText">입력 조건을 바탕으로 폐열 회수 기술 조합의 도입 적합성을 판단합니다.</span></div><div class="result-grid"><div class="metric"><div class="label">주요 회수 방식</div><div id="suitabilityMethod" class="value"></div></div><div class="metric"><div class="label">판단 결과</div><div id="suitabilityResult" class="value"></div></div><div class="metric"><div class="label">Heat Pump 회수량 비중</div><div id="suitabilityHpShare" class="value"></div></div><div class="metric"><div class="label">Plate-HX 회수량 비중</div><div id="suitabilityHxShare" class="value"></div></div></div><p class="caption">본 판단은 현재 조건과 변경 후 조건을 비교한 규칙 기반 판단이며, 여러 후보 시나리오를 자동 생성해 순위화하는 최적화 기능은 아닙니다.</p></div>
<div class="section"><h2>비용대비 편익</h2><div class="one-metric"><div class="metric"><div class="label">비용대비 편익</div><div id="benefitCostBcr" class="value"></div></div></div><p class="caption">비용대비 편익은 상대적 배출권 거래비용 절감량을 기준으로 산정했습니다. 1년차는 초기설치비와 연간 O&amp;M을 포함하고, 2년차 이후는 초기설치비를 제외한 연간 비용 기준으로 계산했습니다.</p></div>
<div class="section scenario-detail-section"><h2>계산 세부값 보기</h2>
  <details class="accordion" open><summary>변경 후 시나리오 세부값 보기</summary><div class="inside">
  <div class="subsection-block"><h3>1. 변경 후 주요 결과</h3><p class="method-note">변경 후 주요 결과는 입력된 폐수 조건 전체에서 회수 가능한 열량을 기준으로 산정하였습니다.</p><div class="result-grid three-highlight"><div class="metric highlight"><div class="label">총 회수열량</div><div id="mainTotHeat" class="value"></div><div class="subunit">kWth</div></div><div class="metric highlight"><div class="label">순 절약전력량</div><div id="mainNetSaving" class="value"></div><div class="subunit">kWh/year</div></div><div class="metric highlight"><div class="label">CO₂ 저감량</div><div id="mainCo2" class="value"></div><div class="subunit">tCO₂/year</div></div></div></div>
  <div class="subsection-block"><h3>2. 편익 항목</h3><div class="two"><div class="metric money-card"><div class="label">내부탄소세 기준 잠재적 편익</div><div id="internalUsd" class="value money-usd"></div><div id="internalEur" class="money-eur"></div></div><div class="metric money-card"><div class="label">중국 ETS 기준 배출권 거래비용</div><div id="chargeUsd" class="value money-usd"></div><div id="chargeEur" class="money-eur"></div></div></div><p class="caption">USD/year 값을 주요 금액으로 표시하고, CNY/year 또는 EUR/year 환산값은 보조 금액으로 함께 제시했습니다.<br>중국 푸젠성 ETS는 CO₂ 1톤당 고정 부과금이 아니라 초과배출량에 배출권 비용을 적용하는 방식입니다.<br>본 모델은 연간 총 CO₂ 배출량 중 13,000 tCO₂를 제외한 초과분만 ETS 비용 산정 대상으로 설정했습니다.<br>ETS 배출권 가격은 70.78 CNY/tCO₂e, 환율은 1 CNY = 0.15 USD로 적용했습니다.</p></div>
  <div class="subsection-block"><h3>3. 총 비용</h3><div class="two"><div class="metric"><div class="label">총 비용 <span class="subunit-inline">(첫 연도 기준)</span></div><div id="costFirstYear" class="value cost-green"></div></div><div class="metric"><div class="label">총 비용 <span class="subunit-inline">(시뮬레이션기간 동안)</span></div><div id="costLifetime" class="value cost-green"></div><div class="money-eur" id="reinvestInfo"></div></div></div></div>
  <details class="accordion detail-toggle"><summary>변경 후 시나리오 구간별 계산 결과 보기</summary><div class="inside"><div class="table-wrap"><table id="detailTable"><thead><tr><th>구간 이름</th><th>발생 폐수유량 (m³/hr)</th><th>처리폐수유량 (m³/hr)</th><th>T_in (°C)</th><th>ΔT (°C)</th><th>HP 처리유량 (m³/hr)</th><th>HX 처리유량 (m³/hr)</th><th>HP 실제 회수열량 (kWth)</th><th>HX 회수열량 (kWth)</th><th>총 회수열량 (kWth)</th></tr></thead><tbody></tbody></table></div></div></details>
</div></details>
  <details class="accordion detail-toggle"><summary>현재 폐수조건 계산 세부값 보기</summary><div class="inside"><div class="result-grid"><div class="metric"><div class="label">현재 조건 총 회수열량</div><div id="curHeat" class="value"></div></div><div class="metric"><div class="label">현재 조건 순 절약전력량</div><div id="curSaving" class="value"></div></div><div class="metric"><div class="label">현재 조건 CO₂ 회수효과</div><div id="curCo2" class="value"></div></div><div class="metric"><div class="label">현재 조건 총 비용</div><div id="curCost" class="value"></div></div></div></div></details></div>
<div class="section"><details class="accordion"><summary>고정 가정 및 계산 기준 보기</summary><div class="inside"><h2 style="margin-top:0">고정 가정 및 계산 기준</h2><p class="caption" style="margin:0 0 16px">모든 고정 가정 및 계산기준은 H&amp;M 공급망 내 중국 푸젠성 소재 섬유 염색·가공 협력공장 기준입니다.</p><div class="table-wrap"><table id="assumptionTable"><thead><tr><th>구분</th><th>고정값</th><th>단위</th></tr></thead><tbody></tbody></table></div><div class="notice" style="margin-bottom:0;margin-top:16px"><b>📌 가정사항 요약</b><br>- 염색공정의 특성상 24시간 가동하는 연속공정으로 가정했습니다.<br>- 하루 운전시간은 24 hr/day, 연간 운전일수는 365 day/year로 고정했습니다.<br>- 냉각기준온도는 25°C로 고정하며, T_in이 25°C 이하이면 회수열량은 0 kWth로 처리합니다.<br>- Heat Pump 회수열량은 처리대상 열량에 열회수효율 70%를 적용하여 계산합니다.<br>- 회수열량의 전력 환산에는 기존 열공급 보일러 효율 0.8을 적용합니다.<br>- Plate-HX는 열회수효율 50.3171%, 폐수관 압력손실 70 kPa, 상수관 압력손실 50 kPa, 펌프 효율 0.5, 1기당 처리유량 10 m³/hr를 적용합니다.</div></div></details></div>
<div class="section"><p class="caption" style="margin:0">본 모델은 온도, 폐수 유량, 처리비율 등 일부 핵심 변수와 고정 가정값을 바탕으로 산정한 예비 평가 모델입니다. 따라서 실제 공장의 세부 공정 정보, 설비 사양, 운전 조건, 에너지 사용량 등이 추가로 반영되어 고정 가정값을 조정할 경우, 보다 정밀한 폐열 회수 효과와 경제성 평가가 가능합니다.</p></div>

</div></div>
<script>
const DEFAULT_CURRENT={{ default_current|safe }};const DEFAULT_CHANGED={{ default_changed|safe }};function rowObj(a){return{name:a[0],q_raw:a[1],q_treated:a[2],temp:a[3],hp:a[4],hx:a[5]}}let currentRows=DEFAULT_CURRENT.map(rowObj);let changedRows=DEFAULT_CHANGED.map(rowObj);
function renderRows(type){const rows=type==='current'?currentRows:changedRows;const tbody=document.querySelector(`#${type}Table tbody`);tbody.innerHTML='';rows.forEach((row,i)=>{const tr=document.createElement('tr');tr.innerHTML=`<td><input value="${row.name??''}" oninput="updateRow('${type}',${i},'name',this.value)"></td><td><input type="number" step="0.0001" value="${row.q_raw??0}" oninput="updateRow('${type}',${i},'q_raw',this.value)"></td><td><input type="number" step="0.0001" value="${row.q_treated??0}" oninput="updateRow('${type}',${i},'q_treated',this.value)"></td><td><input type="number" step="0.01" value="${row.temp??0}" oninput="updateRow('${type}',${i},'temp',this.value)"></td><td><input type="number" step="0.01" min="0" max="100" value="${row.hp??0}" oninput="updateRow('${type}',${i},'hp',this.value)"></td><td><input type="number" step="0.01" min="0" max="100" value="${row.hx??0}" oninput="updateRow('${type}',${i},'hx',this.value)"></td><td><button type="button" class="btn-danger" onclick="deleteRow('${type}',${i})">삭제</button></td>`;tbody.appendChild(tr);});}
function updateRow(type,i,key,val){(type==='current'?currentRows:changedRows)[i][key]=val}function addRow(type){const rows=type==='current'?currentRows:changedRows;rows.push({name:(type==='current'?'현재 추가구간':'변경 추가구간')+' '+(rows.length+1),q_raw:50,q_treated:50,temp:45,hp:type==='current'?0:50,hx:type==='current'?100:0});renderRows(type)}function deleteRow(type,i){(type==='current'?currentRows:changedRows).splice(i,1);renderRows(type)}function resetRows(type){if(type==='current')currentRows=DEFAULT_CURRENT.map(rowObj);else changedRows=DEFAULT_CHANGED.map(rowObj);renderRows(type)}function setText(id,v){const el=document.getElementById(id);if(el) el.textContent=v??''}function fillTable(sel,rows,cols){const tb=document.querySelector(sel+' tbody');tb.innerHTML='';rows.forEach(r=>{const tr=document.createElement('tr');tr.innerHTML=cols.map(c=>`<td>${Array.isArray(r)?r[c]:(r[c]??'')}</td>`).join('');tb.appendChild(tr);});}
function drawLineChart(rows){
  const svg=document.getElementById('bcrChart');
  svg.innerHTML='';
  if(!rows||!rows.length){
    svg.innerHTML='<text x="30" y="50" class="svg-label">그래프를 계산할 수 없습니다.</text>';
    return;
  }

  const W=900,H=330,L=82,R=42,T=34,B=62,iw=W-L-R,ih=H-T-B;
  const values=rows.map(r=>Number(r.bcr)).filter(v=>Number.isFinite(v));
  if(!values.length){
    svg.innerHTML='<text x="30" y="50" class="svg-label">그래프를 계산할 수 없습니다.</text>';
    return;
  }

  let minY=Math.min(...values,0);
  let maxY=Math.max(...values,0,1);
  if(minY===maxY){
    minY-=1;
    maxY+=1;
  }
  const pad=(maxY-minY)*0.18;
  minY-=pad;
  maxY+=pad;

  const x=i=>rows.length===1?L+iw/2:L+(i/(rows.length-1))*iw;
  const y=v=>T+((maxY-v)/(maxY-minY))*ih;
  const lastYear=Number(rows[rows.length-1].year);
  const labelYears=new Set([1,5,10,15,20,25,30,lastYear].filter(v=>v<=lastYear));

  for(let g=0;g<=4;g++){
    const val=maxY-(g/4)*(maxY-minY);
    const yy=y(val);
    svg.innerHTML+=`<line x1="${L}" y1="${yy}" x2="${W-R}" y2="${yy}" class="gridline"/><text x="14" y="${yy+4}" class="svg-year">${val.toFixed(1)}</text>`;
  }

  const zeroY=y(0);
  svg.innerHTML+=`<line x1="${L}" y1="${T}" x2="${L}" y2="${H-B}" class="axis"/>`;
  svg.innerHTML+=`<line x1="${L}" y1="${H-B}" x2="${W-R}" y2="${H-B}" class="axis"/>`;
  const oneY=y(1);
  svg.innerHTML+=`<line x1="${L}" y1="${oneY}" x2="${W-R}" y2="${oneY}" stroke="#cbd5e1" stroke-width="1.2" stroke-dasharray="4 8" opacity="0.9"/>`;
  svg.innerHTML+=`<text x="${W-R-4}" y="${oneY-8}" text-anchor="end" class="svg-year">B/C = 1 기준</text>`;

  const d=rows.map((r,i)=>`${i?'L':'M'} ${x(i)} ${y(Number(r.bcr))}`).join(' ');
  svg.innerHTML+=`<path d="${d}" class="line-path"/>`;

  rows.forEach((r,i)=>{
    const year=Number(r.year), value=Number(r.bcr), xx=x(i), yy=y(value);
    const showLabel=labelYears.has(year);
    svg.innerHTML+=`<circle cx="${xx}" cy="${yy}" r="${showLabel?5:3}" class="dot"/>`;
    if(showLabel){
      const labelY=value>=0?yy-14:yy+24;
      svg.innerHTML+=`<text x="${xx}" y="${labelY}" text-anchor="middle" class="svg-label">${value.toFixed(2)}</text><text x="${xx}" y="${H-22}" text-anchor="middle" class="svg-year">${year}년</text>`;
    }
  });
}
function clampNumber(value, min, max, fallback){
  let v = Number(value);
  if(!Number.isFinite(v)) v = fallback;
  if(v < min) v = min;
  if(v > max) v = max;
  return v;
}
function updateYearDisplay(value){
  const v = Math.round(clampNumber(value, 1, 30, 30));
  const display = document.getElementById('yearDisplay');
  const number = document.getElementById('projectLifetimeNumber');
  if(display) display.textContent = String(v);
  if(number && Number(number.value) !== v) number.value = v;
}
function updateCopDisplay(value){
  const v = clampNumber(value, 3, 6, 4);
  const display = document.getElementById('copDisplay');
  const number = document.getElementById('copNumber');
  if(display) display.textContent = v.toFixed(1);
  if(number && Number(number.value) !== v) number.value = v.toFixed(1);
}
function resetRevealState(){
  document.querySelectorAll('.reveal-item,.reveal-impact-number').forEach(el=>{
    el.classList.remove('revealed','reveal-focus','calculating-glow');
    el.classList.remove('reveal-item','reveal-impact-number');
  });
}
function getRevealSequence(){
  const res=document.getElementById('results');
  const impact=document.querySelector('.impact-section');
  const sequence=[];
  if(impact){
    const h2=impact.querySelector('h2');
    if(h2) sequence.push(h2);
    impact.querySelectorAll('.delta-group').forEach(el=>sequence.push(el));
  }
  res.querySelectorAll(':scope > .section:not(.impact-section)').forEach(el=>sequence.push(el));
  return sequence;
}
function primeRevealTargets(){
  resetRevealState();
  const sequence=getRevealSequence();
  sequence.forEach(el=>el.classList.add('reveal-item'));
  const impact=document.querySelector('.impact-section');
  if(impact){
    impact.querySelectorAll('.impact-number').forEach(el=>el.classList.add('reveal-impact-number'));
  }
  return sequence;
}
function animateResultsSequence(){
  const sequence=getRevealSequence();
  requestAnimationFrame(()=>{
    sequence.forEach((el,i)=>{
      setTimeout(()=>{
        el.classList.add('revealed','calculating-glow');
        if(el.classList.contains('delta-group')) el.classList.add('reveal-focus');
      }, i*260);
    });
    const impact=document.querySelector('.impact-section');
    if(impact){
      impact.querySelectorAll('.impact-number').forEach((el,i)=>{
        setTimeout(()=>el.classList.add('revealed'), 520+i*210);
      });
    }
  });
}
function renderResults(d, shouldScroll=true){
  setText('mainTotHeat',d.main.tot_heat);setText('mainNetSaving',d.main.net_saving);setText('mainCo2',d.main.co2_t);fillTable('#detailTable',d.detail_rows,["구간 이름","발생 폐수유량 (m³/hr)","처리폐수유량 (m³/hr)","T_in (°C)","ΔT (°C)","HP 처리유량 (m³/hr)","HX 처리유량 (m³/hr)","HP 실제 회수열량 (kWth)","HX 회수열량 (kWth)","총 회수열량 (kWth)"]);setText('internalEur',d.carbon.internal_carbon_eur);setText('internalUsd',d.carbon.internal_carbon_usd);setText('chargeEur',d.carbon.emission_charge_cny);setText('chargeUsd',d.carbon.emission_charge_usd);setText('costFirstYear',d.cost.first_year);setText('costLifetime',d.cost.lifetime_total_cost);setText('reinvestInfo','Plate-HX 재설치 반영: '+d.cost.reinvestment_total_cost+' / 연도: '+d.cost.reinvestment_years);drawLineChart(d.chart);fillTable('#chartTable',d.chart.map(r=>[r.year,r.bcr_fmt]),[0,1]);setText('chartCaption',d.chart_caption);setText('breakEvenTitle',d.break_even?.title || '경제성 확보 예상 시점: 산정 불가');setText('breakEvenBody',d.break_even?.body || '시뮬레이션기간 내 비용대비 편익이 1을 초과하지 않습니다.');setText('suitabilityHeadline',d.suitability?.result || '계산 후 결과가 표시됩니다.');setText('suitabilityText',d.suitability?.text || '입력 조건을 바탕으로 폐열 회수 기술 조합의 도입 적합성을 판단합니다.');setText('suitabilityMethod',d.suitability?.main_method || '');setText('suitabilityResult',d.suitability?.result || '');setText('suitabilityHpShare',d.suitability?.hp_share || '');setText('suitabilityHxShare',d.suitability?.hx_share || '');setText('relInternal',d.benefit_cost.relative_internal_carbon_usd);setText('relCharge',d.benefit_cost.relative_emission_charge_usd);setText('totalBenefit',d.benefit_cost.total_benefit);setText('benefitCostCost',d.benefit_cost.first_year_cost);setText('benefitCostBcr',d.benefit_cost.bcr);setText('deltaCo2',d.delta.delta_co2);setText('deltaSaving',d.delta.delta_saving);setText('deltaBenefit',d.delta.total_benefit);setText('deltaInternal',d.delta.internal_carbon_benefit);setText('deltaCharge',d.delta.relative_charge_benefit);setText('deltaCost',d.delta.delta_cost);setText('curHeat',d.current_details.tot_heat);setText('curSaving',d.current_details.net_saving);setText('curCo2',d.current_details.co2_t);setText('curCost',d.current_details.first_year_cost);fillTable('#assumptionTable',d.assumptions,[0,1,2]);
  const res=document.getElementById('results');
  res.classList.remove('show');
  res.style.display='block';
  res.style.visibility='hidden';
  primeRevealTargets();
  setTimeout(()=>{
    res.style.visibility='visible';
    res.classList.add('show');
    if(shouldScroll){
      setTimeout(()=>{
        res.scrollIntoView({behavior:'smooth',block:'start'});
        setTimeout(()=>animateResultsSequence(),900);
      },420);
    } else {
      animateResultsSequence();
    }
  },520);
}
async function calculate(auto=false){
  const error=document.getElementById('errorBox'),loading=document.getElementById('loading');
  error.style.display='none';
  if(!auto)loading.style.display='inline';
  try{
    const res=await fetch('/calculate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({project_lifetime:Number(document.getElementById('projectLifetimeNumber')?.value || 30),cop:Number(document.getElementById('copNumber')?.value || 4),current_rows:currentRows,changed_rows:changedRows})});
    const data=await res.json();
    if(!res.ok||!data.ok)throw new Error(data.error||'계산 실패');
    renderResults(data.result,!auto);
    if(auto){setTimeout(()=>window.scrollTo({top:0,behavior:"auto"}),50);}
  }catch(e){error.textContent=e.message;error.style.display='block'}finally{loading.style.display='none'}
}
if('scrollRestoration' in history){history.scrollRestoration='manual'}
window.addEventListener('load',()=>{window.scrollTo({top:0,left:0,behavior:'auto'});setTimeout(()=>window.scrollTo({top:0,left:0,behavior:'auto'}),120);});
document.getElementById('modelForm').addEventListener('submit',e=>{e.preventDefault();calculate(false)});renderRows('current');renderRows('changed');updateCopDisplay(document.getElementById('copNumber').value);updateYearDisplay(document.getElementById('projectLifetimeNumber').value);window.scrollTo({top:0,left:0,behavior:'auto'});
</script></body></html>
'''

@app.route('/')
def index():
    return render_template_string(HTML, default_current=json.dumps(DEFAULT_CURRENT, ensure_ascii=False), default_changed=json.dumps(DEFAULT_CHANGED, ensure_ascii=False))

@app.route('/calculate', methods=['POST'])
def calculate_api():
    try:
        data = request.get_json(force=True)
        result = compute_payload(data.get('current_rows', []), data.get('changed_rows', []), int(data.get('project_lifetime', 30)), float(data.get('cop', COP)))
        return jsonify({"ok": True, "result": result})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5001))
    app.run(host='0.0.0.0', port=port, debug=False)
