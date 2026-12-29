"""Prometheus and OpenTelemetry metrics setup."""
from prometheus_client import Counter, Histogram, Gauge, generate_latest, REGISTRY
from opentelemetry import metrics

# Reaches past the 120 s provider timeout, so slow calls under load stay measurable.
LATENCY_BUCKETS = [0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 30, 60, 120, 300, 600]


def setup_prometheus_metrics():
    """Setup Prometheus metrics for infrastructure."""
    # These are infra metrics, not AI metrics
    request_counter = Counter(
        'http_requests_total',
        'Total HTTP requests',
        ['method', 'endpoint', 'status']
    )

    request_duration = Histogram(
        'http_request_duration_seconds',
        'HTTP request duration',
        ['method', 'endpoint'],
        buckets=LATENCY_BUCKETS
    )

    return request_counter, request_duration


# AI Metrics using Prometheus (for compatibility)
_ai_tokens_input_total = Counter(
    'ai_tokens_input_total',
    'Total input tokens used',
    ['provider', 'model']
)

_ai_tokens_output_total = Counter(
    'ai_tokens_output_total',
    'Total output tokens used',
    ['provider', 'model']
)

_ai_ratelimit_usage_ratio = Gauge(
    'ai_ratelimit_usage_ratio',
    'Rate limit usage ratio (0-1)',
    ['provider', 'model', 'limit_type']
)

_ai_request_errors_total = Counter(
    'ai_request_errors_total',
    'Total AI request errors',
    ['phase', 'error_type']
)

_ai_timeout_total = Counter(
    'ai_timeout_total',
    'Total AI timeouts',
    ['phase']
)

_ai_provider_429_total = Counter(
    'ai_provider_429_total',
    'Total 429 (rate limit) errors from provider',
    ['provider', 'model']
)

_ai_provider_5xx_total = Counter(
    'ai_provider_5xx_total',
    'Total 5xx errors from provider',
    ['provider']
)

_ai_request_duration_seconds = Histogram(
    'ai_request_duration_seconds',
    'AI request duration in seconds',
    ['endpoint'],
    buckets=LATENCY_BUCKETS
)

_ai_agent_runs_total = Counter(
    'ai_agent_runs_total',
    'Total agent runs',
    ['agent']
)

_ai_agent_success_total = Counter(
    'ai_agent_success_total',
    'Total successful agent runs',
    ['agent']
)

_ai_requests_in_flight = Gauge(
    'ai_requests_in_flight',
    'Current AI requests in flight',
    ['endpoint']
)


_ad_results_total = Counter('ad_results_total', 'Ads by outcome', ['status'])

_ad_duration_seconds = Histogram(
    'ad_duration_seconds',
    'Time to produce an ad, from the first draft to the last review',
    ['status'],
    buckets=LATENCY_BUCKETS
)

_ad_rounds = Histogram('ad_rounds', 'Writer and reviewer rounds per ad', buckets=[1, 2, 3, 4, 5])

_ad_rejections_total = Counter(
    'ad_rejections_total',
    'Reasons why the reviewer sent a draft back; one draft can have several',
    ['reason']
)

_ad_editor_score = Histogram(
    'ad_editor_score',
    'Editor model score per draft and criterion, from 1 to 5',
    ['criterion'],
    buckets=[1, 2, 3, 4, 5]
)

# Start every outcome at zero: increase() misses the first event of a new series.
for _status in ('approved', 'max_rounds_reached', 'failed'):
    _ad_results_total.labels(status=_status)


class AdMetrics:
    """Outcome and quality of the ads."""

    @staticmethod
    def record_ad(status: str, duration_seconds: float, rounds: int | None = None):
        """Record a finished ad; rounds is None when it failed."""
        _ad_results_total.labels(status=status).inc()
        _ad_duration_seconds.labels(status=status).observe(duration_seconds)
        if rounds is not None:
            _ad_rounds.observe(rounds)

    @staticmethod
    def record_rejection(reason: str):
        _ad_rejections_total.labels(reason=reason).inc()

    @staticmethod
    def record_score(criterion: str, score: int):
        _ad_editor_score.labels(criterion=criterion).observe(score)


ad_metrics = AdMetrics()


class AIMetrics:
    """AI metrics helper class."""

    @staticmethod
    def record_tokens(provider: str, model: str, input_tokens: int, output_tokens: int):
        """Record token usage."""
        _ai_tokens_input_total.labels(
            provider=provider, model=model).inc(input_tokens)
        _ai_tokens_output_total.labels(
            provider=provider, model=model).inc(output_tokens)

    @staticmethod
    def record_ratelimit_usage(provider: str, model: str, limit_type: str, ratio: float):
        """Record rate limit usage ratio (0-1)."""
        _ai_ratelimit_usage_ratio.labels(
            provider=provider,
            model=model,
            limit_type=limit_type
        ).set(ratio)

    @staticmethod
    def record_error(phase: str, error_type: str):
        """Record an AI request error."""
        _ai_request_errors_total.labels(
            phase=phase, error_type=error_type).inc()

    @staticmethod
    def record_timeout(phase: str):
        """Record an AI timeout."""
        _ai_timeout_total.labels(phase=phase).inc()

    @staticmethod
    def record_provider_429(provider: str, model: str):
        """Record a 429 error from provider."""
        _ai_provider_429_total.labels(provider=provider, model=model).inc()

    @staticmethod
    def record_provider_5xx(provider: str):
        """Record a 5xx error from provider."""
        _ai_provider_5xx_total.labels(provider=provider).inc()

    @staticmethod
    def record_request_duration(endpoint: str, duration_seconds: float):
        """Record AI request duration."""
        _ai_request_duration_seconds.labels(
            endpoint=endpoint).observe(duration_seconds)

    @staticmethod
    def record_agent_run(agent: str):
        """Record an agent run."""
        _ai_agent_runs_total.labels(agent=agent).inc()

    @staticmethod
    def record_agent_success(agent: str):
        """Record a successful agent run."""
        _ai_agent_success_total.labels(agent=agent).inc()

    @staticmethod
    def inc_requests_in_flight(endpoint: str):
        """Increment requests in flight."""
        _ai_requests_in_flight.labels(endpoint=endpoint).inc()

    @staticmethod
    def dec_requests_in_flight(endpoint: str):
        """Decrement requests in flight."""
        _ai_requests_in_flight.labels(endpoint=endpoint).dec()


# Global instance
ai_metrics = AIMetrics()


def get_metrics():
    """Get Prometheus metrics endpoint content."""
    return generate_latest(REGISTRY)
