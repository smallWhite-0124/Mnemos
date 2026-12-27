(function () {
  const canvas = document.getElementById("live2dCanvas");
  const button = document.querySelector(".creature-button");

  const EMOTION_EXPRESSIONS = {
    happy: { normal: "星星眼", intense: "开心兴奋", threshold: 0.56 },
    curious: "问号",
    concerned: "悲伤",
    embarrassed: "脸红",
    bored: "呆呆眼",
    sleepy: "闭眼口水",
  };

  const MOTION_DURATIONS = {
    tilt: 760,
    nod: 620,
    wave: 1050,
    shrink: 900,
    look_away: 900,
  };

  class AvatarController {
    constructor() {
      this.app = null;
      this.model = null;
      this.ready = false;
      this.baseScale = 1;
      this.mouthTimer = null;
      this.mouthTarget = 0;
      this.mouthValue = 0;
      this.audioLevel = null;
      this.currentMotion = null;
      this.currentExpression = null;
      this.meta = {};
      this.presence = "idle";
      this.gesture = null;
      this.pointer = null;
      this.pointerTimer = null;
      this.typingEnergy = 0;
      this.lastInputAt = 0;
      this._lastFrameAt = performance.now();
      this._expressionToken = 0;
      this._temporaryExpressionTimer = null;
      this.idleVariationTimer = null;
    }

    async init(config = {}) {
      if (config.mode !== "live2d") return false;
      if (!window.PIXI || !PIXI.live2d || !PIXI.live2d.Live2DModel) {
        console.warn("Live2D runtime unavailable; using SVG avatar");
        return false;
      }
      try {
        await this._load(config.model_url);
        this._bindInputReactions();
        return true;
      } catch (error) {
        console.error("Live2D model failed to load; using SVG avatar", error);
        return false;
      }
    }

    async _load(modelUrl) {
      this.app = new PIXI.Application({
        view: canvas,
        width: 292,
        height: 260,
        antialias: true,
        autoDensity: true,
        resolution: Math.min(window.devicePixelRatio || 1, 2),
        backgroundColor: 0x000000,
        backgroundAlpha: 0,
        powerPreference: "high-performance",
      });

      this.model = await PIXI.live2d.Live2DModel.from(modelUrl, {
        autoInteract: false,
      });
      this.model.anchor.set(0.5, 0.5);
      this.baseScale =
        Math.min(286 / this.model.width, 254 / this.model.height) * 1.16;
      this.model.scale.set(this.baseScale);
      this.model.position.set(146, 138);
      this.app.stage.addChild(this.model);
      this._bindModelUpdate();
      this.ready = true;
      button.classList.add("live2d-ready");
      button.dataset.avatar = "live2d";
      button.dataset.expression = "neutral";
      this.model.motion("Idle");
      this._scheduleIdleVariation();
      return this.model;
    }

    _bindModelUpdate() {
      const core = this.model?.internalModel?.coreModel;
      if (!core || !core.update) return;
      const originalUpdate = core.update.bind(core);
      core.update = () => {
        const now = performance.now();
        const dt = Math.min(0.1, Math.max(0.001, (now - this._lastFrameAt) / 1000));
        this._lastFrameAt = now;
        this._applyProceduralMotion(dt);
        return originalUpdate();
      };
    }

    _bindInputReactions() {
      if (!button || button.dataset.inputReactionsBound === "true") return;
      button.dataset.inputReactionsBound = "true";

      button.addEventListener("pointermove", (event) => {
        if (event.pointerType === "touch") return;
        const rect = button.getBoundingClientRect();
        this.pointer = {
          x: ((event.clientX - rect.left) / rect.width) * 2 - 1,
          y: ((event.clientY - rect.top) / rect.height) * 2 - 1,
        };
        clearTimeout(this.pointerTimer);
        this.pointerTimer = setTimeout(() => {
          this.pointer = null;
        }, 1800);
      });

      button.addEventListener("pointerleave", () => {
        this.pointer = null;
      });

      window.addEventListener(
        "keydown",
        (event) => {
          const target = event.target;
          const isTyping =
            target instanceof HTMLTextAreaElement ||
            target instanceof HTMLInputElement ||
            target?.isContentEditable;
          if (!isTyping || event.isComposing || event.repeat) return;
          this.typingEnergy = Math.min(1, this.typingEnergy + 0.13);
          this.lastInputAt = performance.now();
        },
        { passive: true }
      );
    }

    _scheduleIdleVariation() {
      clearTimeout(this.idleVariationTimer);
      const delay = 9000 + Math.random() * 9000;
      this.idleVariationTimer = setTimeout(() => {
        if (this.ready && this.presence === "idle" && !this.gesture) {
          this.playMotion(Math.random() < 0.58 ? "tilt" : "nod");
        }
        this._scheduleIdleVariation();
      }, delay);
    }

    setPresence(state) {
      this.presence = state;
      button.dataset.presence = state;
      if (!this.model) return;

      if (state === "speaking") {
        this._startMouth();
      } else {
        this._stopMouth();
      }

      this.model.alpha =
        state === "sleeping" ? 0.72 : state === "sleepy" ? 0.88 : 1;

      if (state === "sleeping" || state === "sleepy") {
        this._setExpression("闭眼口水");
      } else {
        this._restoreEmotionExpression();
      }
    }

    setAudioLevel(level) {
      if (level == null) {
        this.audioLevel = null;
        return;
      }
      this.audioLevel = Math.max(0, Math.min(1, Number(level) || 0));
    }

    setMeta(meta = {}) {
      this.meta = { ...meta };
      button.dataset.emotion = meta.emotion || "neutral";
      if (meta.gaze === "away") button.dataset.gaze = "away";
      else if (meta.gaze === "down") button.dataset.gaze = "down";
      else button.dataset.gaze = "user";
      this._restoreEmotionExpression();
    }

    async _setExpression(name, force = false) {
      if (!this.model) return false;
      if (!force && this.currentExpression === name) return true;

      this._expressionToken += 1;
      const token = this._expressionToken;
      try {
        if (!name) {
          const manager = this.model.internalModel?.motionManager?.expressionManager;
          manager?.stopAllExpressions?.();
          this.currentExpression = null;
          button.dataset.expression = "neutral";
          return true;
        }
        const applied = await this.model.expression(name);
        if (this._expressionToken !== token) return false;
        if (applied) {
          this.currentExpression = name;
          button.dataset.expression = name;
        }
        return Boolean(applied);
      } catch (error) {
        console.debug(`Expression unavailable: ${name}`, error);
        return false;
      }
    }

    _restoreEmotionExpression() {
      if (this.presence === "sleeping" || this.presence === "sleepy") {
        this._setExpression("闭眼口水");
        return;
      }
      if (this._temporaryExpressionTimer) return;

      const emotion = this.meta.emotion || "neutral";
      const intensity = Number(this.meta.intensity ?? 0.4);
      let expression = EMOTION_EXPRESSIONS[emotion] || null;
      if (expression && !Array.isArray(expression) && typeof expression === "object") {
        expression =
          intensity >= expression.threshold ? expression.intense : expression.normal;
      }
      this._setExpression(expression);
    }

    _setTemporaryExpression(name, durationMs) {
      clearTimeout(this._temporaryExpressionTimer);
      this._setExpression(name, true);
      this._temporaryExpressionTimer = setTimeout(() => {
        this._temporaryExpressionTimer = null;
      this.idleVariationTimer = null;
        this._restoreEmotionExpression();
      }, durationMs);
    }

    playMotion(motion) {
      if (!this.model || !motion || motion === "idle") return;
      if (!MOTION_DURATIONS[motion]) return;
      this.gesture = {
        name: motion,
        startedAt: performance.now(),
        duration: MOTION_DURATIONS[motion],
        direction: Math.random() < 0.5 ? -1 : 1,
      };
      if (motion === "wave") {
        this._setTemporaryExpression("双手比耶", MOTION_DURATIONS.wave);
      }
    }

    playSpecialMotion(group) {
      if (!this.model || !group) return Promise.resolve(false);
      const allowed = new Set([
        "喷水",
        "开盖",
        "番茄酱",
        "自拍",
        "自拍简单",
        "吹泡泡",
        "重锤出击",
      ]);
      if (!allowed.has(group)) return Promise.resolve(false);
      return Promise.resolve(this.model.motion(group)).catch(() => false);
    }

    _applyProceduralMotion(dt) {
      const core = this.model?.internalModel?.coreModel;
      if (!core) return;

      const now = performance.now();
      const seconds = Math.max(0.001, Math.min(0.1, Number(dt) || 0.016));
      this._lastFrameAt = now;

      let gazeX = 0;
      let gazeY = 0.04;
      if (this.meta.gaze === "away") {
        gazeX = 0.72;
        gazeY = -0.02;
      } else if (this.meta.gaze === "down") {
        gazeX = 0.06;
        gazeY = -0.48;
      } else if (this.pointer) {
        gazeX = Math.max(-0.72, Math.min(0.72, this.pointer.x * 0.72));
        gazeY = Math.max(-0.48, Math.min(0.48, -this.pointer.y * 0.48));
      } else {
        gazeX = Math.sin(now * 0.00047) * 0.035;
        gazeY = 0.03 + Math.sin(now * 0.00031) * 0.018;
      }

      this._moveParameter("ParamEyeBallX", gazeX, 10, seconds);
      this._moveParameter("ParamEyeBallY", gazeY, 10, seconds);
      this._setParameter("ParamAngleX", gazeX * 4.2);
      this._setParameter("ParamAngleY", -gazeY * 4.5);
      this._setParameter("ParamAngleZ", 0);
      this._setParameter("ParamBodyAngleX", gazeX * 1.4);
      this._setParameter("ParamBodyAngleY", Math.sin(now * 0.0011) * 0.32);
      this._setParameter("ParamBodyAngleZ", Math.sin(now * 0.00083) * 0.45);

      const gesture = this.gesture;
      if (gesture) {
        const t = Math.min(1, (now - gesture.startedAt) / gesture.duration);
        const wave = Math.sin(t * Math.PI);
        if (gesture.name === "nod") {
          const nod = Math.sin(t * Math.PI * 4) * wave;
          this._setParameter("ParamAngleY", -gazeY * 4.5 + nod * 5.2);
          this._setParameter("ParamBodyAngleY", nod * 0.9);
        } else if (gesture.name === "tilt") {
          this._setParameter("ParamAngleZ", wave * 8.5 * gesture.direction);
          this._setParameter("ParamBodyAngleZ", wave * 1.6);
        } else if (gesture.name === "wave") {
          const bounce = Math.abs(Math.sin(t * Math.PI * 2));
          this._setParameter("ParamBodyAngleY", bounce * 1.4);
          this._setParameter("ParamBodyAngleZ", Math.sin(t * Math.PI * 2) * 1.2);
        } else if (gesture.name === "shrink") {
          const dip = Math.sin(t * Math.PI);
          this.model.scale.set(this.baseScale * (1 - dip * 0.035));
          this.model.y = 138 + dip * 3;
        } else if (gesture.name === "look_away") {
          this._moveParameter("ParamEyeBallX", 0.72, 12, seconds);
          this._setParameter("ParamAngleX", 4.8);
        }

        if (t >= 1) {
          this.gesture = null;
          if (gesture.name === "shrink") {
            this.model.scale.set(this.baseScale);
            this.model.y = 138;
          }
        }
      }

      if (this.typingEnergy > 0) {
        const pulse = Math.sin(now * 0.018) * this.typingEnergy;
        const angleY = core.getParameterValueById("ParamAngleY");
        const bodyZ = core.getParameterValueById("ParamBodyAngleZ");
        this._setParameter("ParamAngleY", angleY + pulse * 1.15);
        this._setParameter("ParamBodyAngleZ", bodyZ + pulse * 0.8);
        this.typingEnergy = Math.max(0, this.typingEnergy - seconds * 1.7);
      }

      const target = this.audioLevel != null ? this.audioLevel : this.mouthTimer ? this.mouthTarget : 0;
      this.mouthValue += (target - this.mouthValue) * Math.min(1, seconds * 20);
      this._setParameter("ParamMouthOpenY", this.mouthValue);
    }

    _setParameter(id, value) {
      const core = this.model?.internalModel?.coreModel;
      if (!core) return;
      try {
        core.setParameterValueById(id, value);
      } catch (_) {}
    }


    _moveParameter(id, target, speed, dt) {
      const core = this.model?.internalModel?.coreModel;
      if (!core) return;
      try {
        const current = core.getParameterValueById(id);
        const next = current + (target - current) * Math.min(1, dt * speed);
        core.setParameterValueById(id, next);
      } catch (_) {}
    }

    _startMouth() {
      if (this.mouthTimer) return;
      this.mouthTimer = setInterval(() => {
        const phrase = Math.sin(performance.now() * 0.011);
        this.mouthTarget = 0.08 + Math.max(0, phrase) * 0.24 + Math.random() * 0.2;
      }, 92);
    }

    _stopMouth() {
      if (this.mouthTimer) {
        clearInterval(this.mouthTimer);
        this.mouthTimer = null;
      }
      this.mouthTarget = 0;
    }
  }

  window.MnemosAvatar = new AvatarController();
})();