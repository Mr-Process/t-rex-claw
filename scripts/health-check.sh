#!/bin/bash
# T-Rex Claw OS - Health Check
# Quick system health verification

GREEN='\033[0;32m'
RED='\033[0;31m'
NC='\033[0m'

SERVICES=(
    "trex-traefik|http://localhost:8080/api/rawdata"
    "trex-syve|http://localhost:8000/api/v1/health"
    "trex-landing|http://localhost:3000"
    "trex-control|http://localhost:8081"
    "trex-ollama|http://localhost:11434/api/tags"
    "trex-qdrant|http://localhost:6333/healthz"
    "trex-n8n|http://localhost:5678/healthz"
)

echo "T-Rex Claw OS - Health Check"
echo "============================"
echo ""

ALL_OK=true
for svc in "${SERVICES[@]}"; do
    NAME=$(echo "$svc" | cut -d'|' -f1)
    URL=$(echo "$svc" | cut -d'|' -f2)

    CONTAINER_STATUS=$(docker inspect -f '{{.State.Status}}' "$NAME" 2>/dev/null || echo "not found")

    if [ "$CONTAINER_STATUS" = "running" ]; then
        HTTP_CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$URL" 2>/dev/null || echo "000")
        if [ "$HTTP_CODE" -ge 200 ] && [ "$HTTP_CODE" -lt 400 ]; then
            echo -e "  ${GREEN}OK${NC}  $NAME (HTTP $HTTP_CODE)"
        else
            echo -e "  ${RED}WARN${NC} $NAME (container running, HTTP $HTTP_CODE)"
        fi
    else
        echo -e "  ${RED}FAIL${NC} $NAME ($CONTAINER_STATUS)"
        ALL_OK=false
    fi
done

echo ""
if [ "$ALL_OK" = true ]; then
    echo -e "${GREEN}All systems operational.${NC}"
    exit 0
else
    echo -e "${RED}Some services need attention.${NC}"
    exit 1
fi
