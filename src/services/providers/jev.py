"""
Jev adapter (tài liệu bàn giao §12) — decision model System One qua typesafe_sdk.

Jev KHÔNG phải model sinh câu, KHÔNG thay deterministic ownership/payment/policy
guards. Nó trả **phán quyết có cấu trúc + độ tin cậy** cho 3 loại câu hỏi:

- choice(question, state, options) -> label được chọn + probabilities + confidence
- noul(question, state)            -> giá trị ~0..1 (0.5 = chưa chắc chắn)
- score(question, state, levels)   -> mức trong rubric + confidence

Thiết kế an toàn (tuân thủ A: "thiếu credential chỉ chặn live, không mock kết quả"):
- Chưa có key  -> configured=False, mọi method trả typed_error='NO_KEY' (không gọi mạng).
- Thiếu package-> typed_error='PKG_MISSING' (đảm bảo `pip install typesafe-sdk`).
- Lỗi API thật -> typed_error='API:<status/request_id>' (bảo tồn cho debug).

Import typesafe_sdk LAZY: trong _get_client() (để kiểm tra package) và trong
factory của _ask() (để tạo câu hỏi). Cả hai đều SAU khi đã kiểm tra key, nên
thiếu key/package chỉ cho typed_error, KHÔNG crash. Pin model (jev-latest) —
đổi version phải re-test threshold (best practice từ tài liệu 4b).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class JevResult:
    """Kết quả décision: có giá trị (label/num) HOẶC typed_error, không lẫn lộn."""
    ok: bool = False
    kind: str = ""              # 'choice' | 'noul' | 'score'
    value: Optional[Any] = None # label | float | mức
    confidence: Optional[float] = None
    probabilities: Dict[str, float] = field(default_factory=dict)
    legend: Optional[str] = None
    model: str = ""
    usage: Dict[str, int] = field(default_factory=dict)
    request_id: Optional[str] = None
    latency_ms: Optional[int] = None
    typed_error: Optional[str] = None

    @property
    def value_str(self) -> str:
        return "" if self.value is None else str(self.value)


class JevClient:
    """Wrapper quanh typesafe_sdk.TypeSafeClient (API System One).

    base_url mặc định theo SDK (https://api.typesafe.ai, KHÔNG kèm /v1/systemone —
    SDK tự thêm route). model pin 'jev-latest'; đổi version -> re-test threshold.
    """

    def __init__(self, api_key: Optional[str] = None,
                 base_url: str = "https://api.typesafe.ai",
                 model: str = "jev-latest",
                 timeout: int = 60):
        self.api_key = (api_key or "").strip() or None
        self.base_url = base_url
        self.model = model
        self.timeout = timeout
        self._client = None
        self._pkg_missing = False
        self._init_error: Optional[str] = None

    # ------------------------------------------------------------- config
    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _get_client(self):
        """Lazy build TypeSafeClient. Trả None nếu thiếu key/package.

        Phải kiểm tra key TRƯỚC khi build: SDK raise TypeSafeError khi api_key
        rỗng/không hợp lệ - ta muốn typed_error='NO_KEY' thay vì crash.
        """
        if self._pkg_missing:
            return None
        if not self.configured:
            return None
        try:
            import typesafe_sdk  # lazy: không import khi chưa cần
        except Exception:
            self._pkg_missing = True
            return None
        if self._client is None:
            try:
                self._client = typesafe_sdk.TypeSafeClient(
                    api_key=self.api_key, model=self.model,
                    base_url=self.base_url, timeout=self.timeout)
            except Exception as e:
                # Key sai định dạng / bị từ từ chối -> typed_error, không crash
                self._init_error = f"CLIENT_INIT:{type(e).__name__}"
                self._pkg_missing = True
                return None
        return self._client

    # ------------------------------------------------------------- calls
    def _ask(self, question_id: str, question_factory, state: Dict[str, Any],
             kind: str, value_extractor, *, request_id: str = "") -> JevResult:
        """Gọi system_one với MỘT câu hỏi; trích kết quả qua value_extractor.

        `question_factory` là callable trả về đối tượng câu hỏi (lazy build).
        Nhận factory thay vì object để import typesafe_sdk xảy ra SAU khi đã
        kiểm tra key: thiếu key phải trả typed_error='NO_KEY', không phải
        crash ModuleNotFoundError.
        """
        client = self._get_client()
        if client is None:
            if self._init_error:
                return JevResult(ok=False, kind=kind, typed_error=self._init_error,
                                 model=self.model, request_id=request_id or None)
            if self._pkg_missing:
                return JevResult(ok=False, kind=kind, typed_error="PKG_MISSING",
                                 model=self.model,
                                 request_id=request_id or None)
            return JevResult(ok=False, kind=kind, typed_error="NO_KEY",
                             model=self.model, request_id=request_id or None)
        try:
            question_obj = question_factory()
        except ImportError:
            return JevResult(ok=False, kind=kind, typed_error="PKG_MISSING",
                             model=self.model, request_id=request_id or None)
        import time
        t0 = time.time()
        try:
            resp = client.system_one(
                state, {question_id: question_obj},
                model=self.model,
                timeout=self.timeout,
            )
        except Exception as e:  # TypeSafeAPIError, TimeoutError, ...
            status = getattr(e, "status", None)
            rid = getattr(e, "request_id", None)
            return JevResult(ok=False, kind=kind, model=self.model,
                             latency_ms=int((time.time() - t0) * 1000),
                             typed_error=f"API:{status}:{rid}"
                             if status is not None else f"API:{type(e).__name__}",
                             request_id=rid)
        # Trích câu trả lời
        ans = None
        answers = getattr(resp, "answers", None)
        if isinstance(answers, dict):
            ans = answers.get(question_id)
        elif answers is not None:  # có thể là object
            try:
                ans = getattr(answers, question_id)
            except Exception:
                ans = None
        value = value_extractor(ans) if ans is not None else None
        confidence = getattr(ans, "confidence", None) if ans is not None else None
        probs = getattr(ans, "probabilities", None) if ans is not None else None
        legend = getattr(ans, "legend", None) if ans is not None else None
        usage = resp.usage.model_dump() if hasattr(resp.usage, "model_dump") \
            else dict(resp.usage or {})
        if value is None:
            return JevResult(ok=False, kind=kind, model=self.model,
                             usage=usage,
                             latency_ms=int((time.time() - t0) * 1000),
                             typed_error="EMPTY_ANSWER")
        return JevResult(ok=True, kind=kind, value=value, confidence=confidence,
                         probabilities=dict(probs or {}), legend=legend,
                         model=getattr(resp, "model", self.model),
                         usage=usage,
                         request_id=getattr(resp, "request_id", None),
                         latency_ms=int((time.time() - t0) * 1000))

    def choice(self, question: str, state: Dict[str, Any],
               options: List[str], *, request_id: str = "") -> JevResult:
        """Chọn 1 trong tập options (phân loại intent, routing team...).

        Cho mỗi option thêm description nếu muốn (dict: name->desc); nếu truyền
        list tên đơn giản, description = None (SDK cho phép).
        """
        criteria = {opt: None for opt in options} if \
            isinstance(options, list) else dict(options)

        def _build():
            from typesafe_sdk import Choice  # lazy: sau khi đã check key
            return Choice(instructions=question, criteria=criteria)

        return self._ask("q", _build, state, "choice",
                         lambda a: a.choice, request_id=request_id)

    def noul(self, question: str, state: Dict[str, Any], *,
             request_id: str = "") -> JevResult:
        """Phe phán quyết có/không -> giá trị ~0..1 (0.5 = chưa chắc chắn).

        Dùng cho grounding/review: 'liệu claim này có trong evidence không?'
        """
        def _build():
            from typesafe_sdk import Noul  # lazy: sau khi đã check key
            return Noul(instructions=question)

        return self._ask("q", _build, state, "noul",
                         lambda a: float(a.noul), request_id=request_id)

    def score(self, question: str, state: Dict[str, Any],
              rubric_levels: List[str], *, request_id: str = "") -> JevResult:
        """Đánh giá theo rubric/level (rerank, urgency, quality...).

        value = score (float 0..1), legend = map level -> mô tả, confidence kèm theo.
        """
        def _build():
            from typesafe_sdk import Score  # lazy: sau khi đã check key
            return Score(instructions=question, criteria=list(rubric_levels))

        return self._ask("q", _build, state, "score",
                         lambda a: a.score, request_id=request_id)

    def score_batch(self, question: str, items: List[Dict[str, Any]],
                    rubric_levels: List[str], *,
                    request_id: str = "") -> JevResult:
        """NHIỀU câu Score trong MỘT request (best practice docs: hỏi cùng lúc).

        items: list các state (mỗi phần tử là 1 dict). Trả value = {index: score}.
        """
        client = self._get_client()
        if client is None:
            if self._init_error:
                return JevResult(ok=False, kind="score", typed_error=self._init_error,
                                 model=self.model)
            if self._pkg_missing:
                return JevResult(ok=False, kind="score", typed_error="PKG_MISSING",
                                 model=self.model)
            return JevResult(ok=False, kind="score", typed_error="NO_KEY",
                             model=self.model)
        import time
        t0 = time.time()
        try:
            from typesafe_sdk import Score  # lazy: sau khi đã check key
        except ImportError:
            return JevResult(ok=False, kind="score", typed_error="PKG_MISSING",
                             model=self.model)
        questions = {
            f"item_{i}": Score(instructions=question, criteria=list(rubric_levels))
            for i in range(len(items))
        }
        try:
            resp = client.system_one(items if len(items) > 1 else items[0],
                                    questions, model=self.model, timeout=self.timeout)
        except Exception as e:
            status = getattr(e, "status", None)
            rid = getattr(e, "request_id", None)
            return JevResult(ok=False, kind="score", model=self.model,
                             latency_ms=int((time.time() - t0) * 1000),
                             typed_error=f"API:{status}:{rid}" if status is not None
                             else f"API:{type(e).__name__}", request_id=rid)
        answers = getattr(resp, "answers", {}) or {}
        scores: Dict[str, float] = {}
        for i in range(len(items)):
            key = f"item_{i}"
            ans = answers.get(key) if isinstance(answers, dict) else None
            if ans is None:
                return JevResult(ok=False, kind="score", model=self.model,
                                 typed_error="EMPTY_ANSWER",
                                 latency_ms=int((time.time() - t0) * 1000))
            scores[str(i)] = float(ans.score)
        usage = resp.usage.model_dump() if hasattr(resp.usage, "model_dump") \
            else dict(resp.usage or {})
        return JevResult(ok=True, kind="score", value=scores,
                         model=getattr(resp, "model", self.model), usage=usage,
                         request_id=getattr(resp, "request_id", None),
                         latency_ms=int((time.time() - t0) * 1000))

    # ------------------------------------------------------------- helper
    def ping(self, *, request_id: str = "") -> JevResult:
        """Smoke-test 1 request thật (để ghi model/version/giá vào data card).

        Trả typed_error rõ (NO_KEY / PKG_MISSING / API:...) - KHÔNG bịa kết quả.
        """
        q = "Is this about billing?"
        return self.noul(q, {"state": "I was charged twice."}, request_id=request_id)