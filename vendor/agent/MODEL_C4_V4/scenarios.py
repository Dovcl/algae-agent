"""Scenario (what-if) questions: input changes applied to the TFT before forecasting again.

Each entry: (id, type, question template with [지점], changes for forecast_service.forecast_asof).
S1 = one variable, S2 = several variables changed together.
"""
SINGLE = "S1 · 단일 변수 시나리오"
COMBINED = "S2 · 복합 변수 시나리오"
ASK = "7일 후 유해남조류 세포수와 조류경보 단계는 어떻게 달라지며, 관리기관은 무엇을 준비해야 하는가?"

QUESTIONS = [
    ("S1-01", SINGLE, f"[지점]에서 총인(TP)이 10% 증가한다면 {ASK}", [{"var": "TP", "op": "mul", "value": 1.10}]),
    ("S1-02", SINGLE, f"[지점]에서 총인(TP)이 10% 감소한다면 {ASK}", [{"var": "TP", "op": "mul", "value": 0.90}]),
    ("S1-03", SINGLE, f"[지점]에서 총질소(TN)가 10% 증가한다면 {ASK}", [{"var": "TN", "op": "mul", "value": 1.10}]),
    ("S1-04", SINGLE, f"[지점]의 수온이 2℃ 높다면 {ASK}", [{"var": "WT", "op": "add", "value": 2}]),
    ("S1-05", SINGLE, f"[지점]의 다음 주 예보 최고기온이 3℃ 더 높다면 {ASK}", [{"var": "Forecast_Temp", "op": "add", "value": 3}]),
    ("S1-06", SINGLE, f"[지점]에 최근 2주 강수량이 2배였다면 {ASK}", [{"var": "Prec", "op": "mul", "value": 2.0}]),
    ("S1-07", SINGLE, f"[지점]의 상류·지점 방류량이 30% 감소한다면 {ASK}", [{"var": "Discharge", "op": "mul", "value": 0.70}]),
    ("S1-08", SINGLE, f"[지점]의 상류·지점 방류량이 30% 증가한다면 {ASK}", [{"var": "Discharge", "op": "mul", "value": 1.30}]),
    ("S1-09", SINGLE, f"[지점]의 최근 유해남조류 세포수가 절반 수준이었다면 {ASK}", [{"var": "Cyanocell", "op": "mul", "value": 0.50}]),
    ("S1-10", SINGLE, f"[지점]의 클로로필-a 농도가 20% 증가한다면 {ASK}", [{"var": "Chla", "op": "mul", "value": 1.20}]),
    ("S2-01", COMBINED, f"[지점]에서 총인(TP)이 10% 증가하고 수온이 2℃ 높다면 {ASK}",
     [{"var": "TP", "op": "mul", "value": 1.10}, {"var": "WT", "op": "add", "value": 2}]),
    ("S2-02", COMBINED, f"[지점]에서 총인(TP)과 총질소(TN)가 함께 20% 증가한다면 {ASK}",
     [{"var": "TP", "op": "mul", "value": 1.20}, {"var": "TN", "op": "mul", "value": 1.20}]),
    ("S2-03", COMBINED, f"[지점]에 폭염과 가뭄이 겹쳐 수온 2℃·관측 기온 3℃·다음 주 예보 최고기온 3℃가 높고 최근 2주 강수가 없었다면 {ASK}",
     [{"var": "WT", "op": "add", "value": 2}, {"var": "Temp", "op": "add", "value": 3},
      {"var": "Forecast_Temp", "op": "add", "value": 3}, {"var": "Prec", "op": "set", "value": 0}]),
    ("S2-04", COMBINED, f"[지점]에서 방류량이 30% 줄어 물이 정체되고 수온이 2℃ 높다면 {ASK}",
     [{"var": "Discharge", "op": "mul", "value": 0.70}, {"var": "WT", "op": "add", "value": 2}]),
    ("S2-05", COMBINED, f"[지점]에 집중호우로 최근 2주 강수량이 3배, 방류량이 50% 증가하고 수온이 1℃ 낮아졌다면 {ASK}",
     [{"var": "Prec", "op": "mul", "value": 3.0}, {"var": "Discharge", "op": "mul", "value": 1.50},
      {"var": "WT", "op": "add", "value": -1}]),
    ("S2-06", COMBINED, f"[지점]에서 영양염 저감 대책으로 총인(TP)과 총질소(TN)가 각각 20% 줄었다면 {ASK}",
     [{"var": "TP", "op": "mul", "value": 0.80}, {"var": "TN", "op": "mul", "value": 0.80}]),
    ("S2-07", COMBINED, f"[지점]에서 방류량을 50% 늘리고 총인(TP)이 10% 줄었다면 {ASK}",
     [{"var": "Discharge", "op": "mul", "value": 1.50}, {"var": "TP", "op": "mul", "value": 0.90}]),
    ("S2-08", COMBINED, f"[지점]에서 총인(TP)·총질소(TN) 20% 증가, 수온·예보 최고기온 3℃ 상승, 방류량 30% 감소, 강수 없음이 한꺼번에 나타난다면 {ASK}",
     [{"var": "TP", "op": "mul", "value": 1.20}, {"var": "TN", "op": "mul", "value": 1.20},
      {"var": "WT", "op": "add", "value": 3}, {"var": "Forecast_Temp", "op": "add", "value": 3},
      {"var": "Discharge", "op": "mul", "value": 0.70}, {"var": "Prec", "op": "set", "value": 0}]),
]
