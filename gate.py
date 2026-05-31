# gate.py - 水門コントローラー
from machine import Pin
import utime
import config

# 水門状態
ST_UNKNOWN = "不明"
ST_OPEN    = "開"
ST_CLOSED  = "閉"
ST_OPENING = "開中"
ST_CLOSING = "閉中"

# 制御モード
MODE_AUTO        = "auto"
MODE_FORCE_OPEN  = "force_open"
MODE_FORCE_CLOSE = "force_close"

MODE_JP = {
    MODE_AUTO:        "自動",
    MODE_FORCE_OPEN:  "強制開門",
    MODE_FORCE_CLOSE: "強制閉門",
}


class GateController:
    def __init__(self):
        # 水位センサー (プルアップ, LOW=水検知)
        self.sensor1 = Pin(config.PIN_SENSOR_1, Pin.IN, Pin.PULL_UP)
        self.sensor2 = Pin(config.PIN_SENSOR_2, Pin.IN, Pin.PULL_UP)

        # 水門リレー (HIGH=動作)
        self.relay_open  = Pin(config.PIN_RELAY_OPEN,  Pin.OUT, value=0)
        self.relay_close = Pin(config.PIN_RELAY_CLOSE, Pin.OUT, value=0)

        # 手動スイッチ (プルアップ, LOW=押下)
        self.sw_open  = Pin(config.PIN_SW_FORCE_OPEN,  Pin.IN, Pin.PULL_UP)
        self.sw_close = Pin(config.PIN_SW_FORCE_CLOSE, Pin.IN, Pin.PULL_UP)

        try:
            self.led = Pin("LED", Pin.OUT)
        except Exception:
            self.led = Pin(25, Pin.OUT)

        self.gate_state   = ST_UNKNOWN
        self.mode         = MODE_AUTO
        self.motor_on     = False
        self.motor_start  = 0
        self.last_op_time = 0
        self._prev_sw     = (1, 1)  # デバウンス用 (open, close)
        self.history      = []         # 直近20件の操作ログ

        # 運転時間帯 (24要素のboolリスト, main.py で zones.json から上書き可)
        self.zone_hours = [False] * 24
        for s, e in config.OPERATION_ZONES:
            for h in range(s, e + 1):
                self.zone_hours[h] = True

        # センサーデバウンス用 (起動時の読み取り値を初期確定値とする)
        self._sensor_raw    = self.s1() and self.s2()
        self._sensor_since  = utime.time()
        self._sensor_stable = self._sensor_raw

    # ------------------------------------------------------------------
    # センサー読み取り
    # ------------------------------------------------------------------
    def s1(self):
        return self.sensor1.value() == 1

    def s2(self):
        return self.sensor2.value() == 1

    def water(self):
        return self.s1() or self.s2()

    # ------------------------------------------------------------------
    # ログ
    # ------------------------------------------------------------------
    def _log(self, msg):
        t = utime.localtime()  # RTC が JST を保持しているので変換不要
        entry = "{}-{:02d}-{:02d} {:02d}:{:02d} {}".format(
            t[0], t[1], t[2], t[3], t[4], msg)
        self.history.append(entry)
        if len(self.history) > 20:
            self.history.pop(0)
        print(entry)

    # ------------------------------------------------------------------
    # モーター制御
    # ------------------------------------------------------------------
    def _start_opening(self):
        self.relay_close.value(0)
        utime.sleep_ms(200)
        self.relay_open.value(1)
        self.gate_state  = ST_OPENING
        self.motor_on    = True
        self.motor_start = utime.time()
        self._log("開門開始")

    def _start_closing(self):
        self.relay_open.value(0)
        utime.sleep_ms(200)
        self.relay_close.value(1)
        self.gate_state  = ST_CLOSING
        self.motor_on    = True
        self.motor_start = utime.time()
        self._log("閉門開始")

    def _stop(self):
        self.relay_open.value(0)
        self.relay_close.value(0)
        self.motor_on     = False
        self.last_op_time = utime.time()
        if self.gate_state == ST_OPENING:
            self.gate_state = ST_OPEN
            self._log("開門完了")
        elif self.gate_state == ST_CLOSING:
            self.gate_state = ST_CLOSED
            self._log("閉門完了")
        else:
            self._log("モーター停止")

    # ------------------------------------------------------------------
    # 外部コマンド (Webサーバーから呼び出す)
    # ------------------------------------------------------------------
    def force_open(self):
        self.mode = MODE_FORCE_OPEN
        self._log("コマンド:強制開門")

    def force_close(self):
        self.mode = MODE_FORCE_CLOSE
        self._log("コマンド:強制閉門")

    def set_auto(self):
        self.mode = MODE_AUTO
        self._log("コマンド:自動モード")

    def emergency_stop(self):
        self._stop()
        self.mode = MODE_AUTO
        self._log("緊急停止")

    # ------------------------------------------------------------------
    # 運転時間帯判定
    # ------------------------------------------------------------------
    def in_zone(self, hour):
        return self.zone_hours[hour] if 0 <= hour < 24 else False

    # ------------------------------------------------------------------
    # 手動スイッチ読み取り (デバウンス付き)
    # ------------------------------------------------------------------
    def _read_switches(self):
        cur_o = self.sw_open.value()
        cur_c = self.sw_close.value()
        prev_o, prev_c = self._prev_sw
        self._prev_sw = (cur_o, cur_c)

        # 開門スイッチ: 押下→強制開門 / 解放→自動
        if prev_o == 1 and cur_o == 0:
            self.mode = MODE_FORCE_OPEN
            self._log("スイッチ:強制開門")
        elif prev_o == 0 and cur_o == 1:
            self.mode = MODE_AUTO
            self._log("スイッチ:自動モード")

        # 閉門スイッチ: 押下→強制閉門 / 解放→自動
        if prev_c == 1 and cur_c == 0:
            self.mode = MODE_FORCE_CLOSE
            self._log("スイッチ:強制閉門")
        elif prev_c == 0 and cur_c == 1:
            self.mode = MODE_AUTO
            self._log("スイッチ:自動モード")

    # ------------------------------------------------------------------
    # メインループから毎秒呼び出す
    # ------------------------------------------------------------------
    def update(self, current_hour):
        self._read_switches()
        self.led.toggle()

        # モーター動作時間超過チェック → 停止
        if self.motor_on:
            if utime.time() - self.motor_start >= config.GATE_MOTOR_TIME:
                self._stop()
            return  # モーター動作中は制御判断をスキップ

        # --- 強制モード ---
        if self.mode == MODE_FORCE_OPEN:
            if self.gate_state != ST_OPEN:
                self._start_opening()
            return

        if self.mode == MODE_FORCE_CLOSE:
            if self.gate_state != ST_CLOSED:
                self._start_closing()
            return

        # --- 自動モード ---
        # 前回動作からの待機時間チェック
        if self.last_op_time > 0:
            if utime.time() - self.last_op_time < config.GATE_DELAY_TIME:
                return

        in_op = self.in_zone(current_hour)

        # センサーデバウンス: SENSOR_STABLE_TIME 秒間変化なしで確定値を更新
        raw = self.s1() and self.s2()
        now = utime.time()
        if raw != self._sensor_raw:
            self._sensor_raw   = raw
            self._sensor_since = now
        elif now - self._sensor_since >= config.SENSOR_STABLE_TIME:
            self._sensor_stable = raw

        both_on = self._sensor_stable

        # センサー1・2 両方ON (確定) → 閉門 (優先)
        # 運転時間帯 かつ 両方ONでない → 開門
        # 時間外 → 閉門
        if both_on:
            if self.gate_state != ST_CLOSED:
                self._start_closing()
        elif in_op:
            if self.gate_state != ST_OPEN:
                self._start_opening()
        else:
            if self.gate_state != ST_CLOSED:
                self._start_closing()

    # ------------------------------------------------------------------
    # 状態取得
    # ------------------------------------------------------------------
    def get_status(self):
        return {
            "gate":  self.gate_state,
            "mode":  self.mode,
            "s1":    self.s1(),
            "s2":    self.s2(),
            "water": self.water(),
            "motor": self.motor_on,
            "log":   list(self.history[-8:]),
        }
