"""OpenTelemetry bootstrap for vendor-neutral agent observability."""

from __future__ import annotations

import logging

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from core.config import Settings

logger = logging.getLogger(__name__)


def configure_telemetry(app: FastAPI, settings: Settings) -> None:
    """Instrument the API only when telemetry is explicitly enabled.

    Prompt text, completions, and memory are intentionally never attached to
    spans. Operators receive latency, model, route, and error metadata without
    silently exporting user content.
    """

    if not settings.telemetry_enabled:
        return
    if not settings.otel_exporter_otlp_endpoint:
        logger.warning(
            "telemetry disabled: OTEL_EXPORTER_OTLP_ENDPOINT is not configured"
        )
        return

    try:
        provider = TracerProvider(
            resource=Resource.create(
                {
                    "service.name": "trex-syve",
                    "service.version": settings.app_version,
                    "deployment.environment": settings.environment,
                }
            )
        )
        endpoint = f"{str(settings.otel_exporter_otlp_endpoint).rstrip('/')}/v1/traces"
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint))
        )
        trace.set_tracer_provider(provider)
        FastAPIInstrumentor.instrument_app(app, excluded_urls="health,ready")
        logger.info("OpenTelemetry tracing enabled")
    except Exception as exc:  # noqa: BLE001 - tracing must not prevent a safe service start.
        logger.warning("telemetry initialization skipped: %s", exc)
