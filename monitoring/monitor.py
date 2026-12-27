
import os
import json
import re
import base64
import subprocess
from pathlib import Path
from datetime import datetime, timezone

# Project paths
PROJECT_DIR = Path(__file__).resolve().parent.parent
REPORT_DIR = PROJECT_DIR / "monitoring" / "reports"
LOG_DIR = PROJECT_DIR / "monitoring" / "logs"

PLAYBOOK = PROJECT_DIR / "ansible/playbooks/groundstation_health.yml"
ANSIBLE_CONFIG = PROJECT_DIR / "ansible/ansible.cfg"
INVENTORY = PROJECT_DIR / "ansible/inventory/hosts.ini"

REPORT_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)


def run_monitoring():

    timestamp = datetime.now(timezone.utc).isoformat()

    print("\nSATELLITE GROUND STATION MONITORING")
    print("=" * 45)
    print("Starting Ansible diagnostics...\n")

    env = os.environ.copy()
    env["ANSIBLE_CONFIG"] = str(ANSIBLE_CONFIG)

    try:
        result = subprocess.run(
            [
                "ansible-playbook",
                str(PLAYBOOK),
                "-i", str(INVENTORY)
            ],
            cwd=PROJECT_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=120
        )

        match = re.search(
            r"MONITORING_JSON_BASE64=([A-Za-z0-9+/=]+)",
            result.stdout
        )

        if not match:
            raise RuntimeError(
                "Structured monitoring data not found. "
                "Check Ansible output and playbook execution."
            )

        decoded = base64.b64decode(match.group(1))
        data = json.loads(decoded.decode("utf-8"))

        checks = {
            "network_interfaces": (
                "OK" if data["network_interfaces"] else "FAILED"
            ),
            "default_gateway": (
                "OK" if data["default_gateway"] else "FAILED"
            ),
            "dns": data["dns_status"],
            "internet": data["internet_status"]
        }

        health_status = (
            "HEALTHY"
            if all(status == "OK" for status in checks.values())
            else "DEGRADED"
        )

        report = {
            "generated_at": timestamp,
            "hostname": data["hostname"],
            "execution_status": (
                "SUCCESS" if result.returncode == 0 else "FAILED"
            ),
            "health_status": health_status,
            "checks": checks,
            "network_interfaces": data["network_interfaces"],
            "default_gateway": data["default_gateway"]
        }

        filename = datetime.now(timezone.utc).strftime(
            "health_%Y%m%d_%H%M%S.json"
        )

        report_file = REPORT_DIR / filename
        latest_file = REPORT_DIR / "latest.json"

        for path in (report_file, latest_file):
            path.write_text(
                json.dumps(report, indent=4),
                encoding="utf-8"
            )

        print("Hostname:", report["hostname"])
        print("Overall health:", health_status)

        for check, status in checks.items():
            print(f"{check}: {status}")

        print("\nJSON report:", report_file)

        with (LOG_DIR / "monitoring.log").open(
            "a", encoding="utf-8"
        ) as log:
            log.write(
                f"{timestamp} | {health_status} | "
                f"{report['hostname']}\n"
            )

        return 0 if result.returncode == 0 else 1

    except Exception as error:
        print("MONITORING ERROR:", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(run_monitoring())
