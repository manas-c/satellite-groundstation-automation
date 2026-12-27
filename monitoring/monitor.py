
import os
import json
import re
import base64
import subprocess
import time
import shutil

from pathlib import Path
from datetime import datetime, timezone


# ==================================================
# PROJECT CONFIGURATION
# ==================================================

PROJECT_DIR = Path(__file__).resolve().parent.parent

REPORT_DIR = PROJECT_DIR / "monitoring" / "reports"
LOG_DIR = PROJECT_DIR / "monitoring" / "logs"

PLAYBOOK = PROJECT_DIR / "ansible/playbooks/groundstation_health.yml"
ANSIBLE_CONFIG = PROJECT_DIR / "ansible/ansible.cfg"
INVENTORY = PROJECT_DIR / "ansible/inventory/hosts.ini"

CPU_WARNING = 85
MEMORY_WARNING = 85
DISK_WARNING = 85

REPORT_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)


# ==================================================
# CPU MONITORING
# ==================================================

def get_cpu_usage():

    def read_cpu():
        with open("/proc/stat", "r", encoding="utf-8") as file:
            values = list(map(int, file.readline().split()[1:]))

        idle = values[3] + (values[4] if len(values) > 4 else 0)
        total = sum(values)

        return total, idle

    total1, idle1 = read_cpu()

    time.sleep(1)

    total2, idle2 = read_cpu()

    total_delta = total2 - total1
    idle_delta = idle2 - idle1

    if total_delta <= 0:
        raise RuntimeError("Unable to calculate CPU utilisation")

    return round(
        (1 - idle_delta / total_delta) * 100, 2
    )


# ==================================================
# MEMORY MONITORING
# ==================================================

def get_memory_usage():

    memory = {}

    with open("/proc/meminfo", "r", encoding="utf-8") as file:

        for line in file:

            key, value = line.split(":", 1)

            if key in ("MemTotal", "MemAvailable"):
                memory[key] = int(value.strip().split()[0])

    total = memory["MemTotal"]
    available = memory["MemAvailable"]

    if total <= 0:
        raise RuntimeError("Invalid memory information")

    used = total - available

    return {
        "total_mb": round(total / 1024, 2),
        "used_mb": round(used / 1024, 2),
        "available_mb": round(available / 1024, 2),
        "usage_percent": round(used / total * 100, 2)
    }


# ==================================================
# DISK MONITORING
# ==================================================

def get_disk_usage():

    disk = shutil.disk_usage(PROJECT_DIR)

    if disk.total <= 0:
        raise RuntimeError("Invalid disk information")

    return {
        "total_gb": round(disk.total / (1024 ** 3), 2),
        "used_gb": round(disk.used / (1024 ** 3), 2),
        "free_gb": round(disk.free / (1024 ** 3), 2),
        "usage_percent": round(
            disk.used / disk.total * 100, 2
        )
    }


# ==================================================
# HEALTH STATUS
# ==================================================

def evaluate_status(value, threshold):

    if value > threshold:
        return "WARNING"

    return "OK"


# ==================================================
# SYSTEM METRICS
# ==================================================

def collect_system_metrics():

    metrics = {}
    checks = {}

    collectors = {
        "cpu": get_cpu_usage,
        "memory": get_memory_usage,
        "disk": get_disk_usage
    }

    for name, collector in collectors.items():

        try:
            metrics[name] = collector()

        except Exception as error:

            metrics[name] = {
                "error": str(error)
            }

    if "error" not in metrics["cpu"] if isinstance(metrics["cpu"], dict) else False:
        pass

    if isinstance(metrics["cpu"], (int, float)):
        checks["cpu"] = evaluate_status(
            metrics["cpu"], CPU_WARNING
        )
    else:
        checks["cpu"] = "UNKNOWN"

    if "error" not in metrics["memory"]:
        checks["memory"] = evaluate_status(
            metrics["memory"]["usage_percent"],
            MEMORY_WARNING
        )
    else:
        checks["memory"] = "UNKNOWN"

    if "error" not in metrics["disk"]:
        checks["disk"] = evaluate_status(
            metrics["disk"]["usage_percent"],
            DISK_WARNING
        )
    else:
        checks["disk"] = "UNKNOWN"

    return metrics, checks


# ==================================================
# MAIN MONITORING ENGINE
# ==================================================

def run_monitoring():

    timestamp = datetime.now(timezone.utc).isoformat()

    print("\nSATELLITE GROUND STATION MONITORING")
    print("=" * 50)

    print("Starting Ansible diagnostics...\n")

    env = os.environ.copy()
    env["ANSIBLE_CONFIG"] = str(ANSIBLE_CONFIG)

    try:

        # ------------------------------------------
        # ANSIBLE NETWORK DIAGNOSTICS
        # ------------------------------------------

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

        # ------------------------------------------
        # NETWORK HEALTH CHECKS
        # ------------------------------------------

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

        # ------------------------------------------
        # SYSTEM RESOURCE MONITORING
        # ------------------------------------------

        print("Collecting system metrics...\n")

        system_metrics, system_checks = collect_system_metrics()

        checks.update(system_checks)

        if result.returncode != 0:
            checks["ansible_execution"] = "FAILED"

        # ------------------------------------------
        # OVERALL HEALTH
        # ------------------------------------------

        health_status = (
            "HEALTHY"
            if result.returncode == 0
            and all(status == "OK" for status in checks.values())
            else "DEGRADED"
        )

        # ------------------------------------------
        # REPORT GENERATION
        # ------------------------------------------

        report = {
            "generated_at": timestamp,
            "hostname": data["hostname"],
            "execution_status": (
                "SUCCESS" if result.returncode == 0 else "FAILED"
            ),
            "health_status": health_status,
            "checks": checks,
            "system_metrics": system_metrics,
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

        # ------------------------------------------
        # CONSOLE OUTPUT
        # ------------------------------------------

        print("Hostname:", report["hostname"])
        print("Overall health:", health_status)

        print("\nNETWORK HEALTH")
        print("-" * 30)

        for check in (
            "network_interfaces",
            "default_gateway",
            "dns",
            "internet"
        ):
            print(f"{check}: {checks[check]}")

        print("\nSYSTEM RESOURCE MONITORING")
        print("-" * 30)

        if isinstance(system_metrics["cpu"], (int, float)):
            print(
                f"CPU utilisation: "
                f"{system_metrics['cpu']}% "
                f"[{checks['cpu']}]"
            )
        else:
            print("CPU utilisation: UNKNOWN")

        for name in ("memory", "disk"):

            metric = system_metrics[name]

            if "error" not in metric:

                print(
                    f"{name.upper()} utilisation: "
                    f"{metric['usage_percent']}% "
                    f"[{checks[name]}]"
                )

            else:
                print(f"{name.upper()}: UNKNOWN")

        print("\nJSON report:", report_file)

        # ------------------------------------------
        # LOGGING
        # ------------------------------------------

        with (LOG_DIR / "monitoring.log").open(
            "a", encoding="utf-8"
        ) as log:

            log.write(
                f"{timestamp} | {health_status} | "
                f"{report['hostname']}\n"
            )

        return 0 if health_status == "HEALTHY" else 1

    except Exception as error:

        print("\nMONITORING ERROR:", error)

        return 1


# ==================================================
# ENTRY POINT
# ==================================================

if __name__ == "__main__":
    raise SystemExit(run_monitoring())
