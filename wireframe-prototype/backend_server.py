"""Run the real Sentinel Vision backend on AWS behind https://sentinel.sarbananda.tech. Everything from the terminal.

  python3 backend_server.py setup      create (or reuse) the server, its disk, access role, firewall and fixed IP
  python3 backend_server.py deploy     ship the current code: build the container on the server, run the
                                       backend tests there, then swap the running container (a few seconds)
  python3 backend_server.py point      send sentinel.sarbananda.tech (CloudFront) to the server
  python3 backend_server.py rollback   send it back to the old demo on Lambda
  python3 backend_server.py protect    daily disk snapshots (kept 3 days) and automatic recovery alarms
  python3 backend_server.py status     what is running where
  python3 backend_server.py check      live check through https://sentinel.sarbananda.tech (writes nothing)

Design: one EC2 t4g.small in Mumbai runs the container (gunicorn, one process, so one screening worker) with
the data folder on the server's disk. Only CloudFront can reach it (port 80 from CloudFront's address list);
there is no SSH: commands go through AWS Systems Manager. CloudFront keeps the HTTPS certificate and address.
"""
import json
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

REGION = "ap-south-1"
NAME = "sentinel-backend"
INSTANCE_TYPE = "t4g.small"
DISK_GB = 20
DISTRIBUTION = "E1QF7NLWATYS33"                                  # sentinel.sarbananda.tech
ALL_VIEWER = "216adef6-5c7f-47e4-b989-5492eafa07d3"              # managed origin request policy
ALL_VIEWER_EXCEPT_HOST = "b689b0a8-53d0-40ab-baf2-68738e2966ac"  # what the Lambda origin needs
SITE_BANNER = "Online build  ·  sample images only  ·  screening engine: stub (simulated results)"
HERE = Path(__file__).resolve().parent
SHIP = ["Dockerfile", ".dockerignore", "requirements-local.txt", "run_local.py", "sentinel", "templates", "static", "tests"]


def aws(*args, region=REGION, check=True):
    cmd = ["aws", *args, "--output", "json"] + (["--region", region] if region else [])
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode and check:
        raise SystemExit(f"aws {' '.join(args[:2])} failed: {out.stderr.strip()[:500]}")
    return json.loads(out.stdout) if out.returncode == 0 and out.stdout.strip() else {}


def iam(*args, check=True):
    return aws("iam", *args, region=None, check=check)


def account():
    return aws("sts", "get-caller-identity", region=None)["Account"]


def bucket():
    return f"{NAME}-deploy-{account()}-{REGION}"


def tags(kind):
    return f"ResourceType={kind},Tags=[{{Key=Name,Value={NAME}}},{{Key=project,Value=sentinel-vision}},{{Key=Backup,Value={NAME}}}]"


def find_instance():
    r = aws("ec2", "describe-instances", "--filters", f"Name=tag:Name,Values={NAME}",
            "Name=instance-state-name,Values=pending,running,stopping,stopped")
    found = [i for res in r["Reservations"] for i in res["Instances"]]
    return found[0] if found else None


# ---------------------------------------------------------------------------------------------- setup

def setup():
    b = bucket()
    if subprocess.run(["aws", "s3api", "head-bucket", "--bucket", b], capture_output=True).returncode:
        aws("s3api", "create-bucket", "--bucket", b, "--create-bucket-configuration", f"LocationConstraint={REGION}")
        aws("s3api", "put-public-access-block", "--bucket", b, "--public-access-block-configuration",
            "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true")
        aws("s3api", "put-bucket-lifecycle-configuration", "--bucket", b, "--lifecycle-configuration", json.dumps(
            {"Rules": [{"ID": "old-releases", "Status": "Enabled", "Filter": {"Prefix": "releases/"},
                        "Expiration": {"Days": 30}}]}))
    print("bucket:", b)

    role = f"{NAME}-ec2"
    if not iam("get-role", "--role-name", role, check=False):
        aws("iam", "create-role", "--role-name", role, "--assume-role-policy-document", json.dumps(
            {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"},
                                                     "Action": "sts:AssumeRole"}]}))
        aws("iam", "attach-role-policy", "--role-name", role,
            "--policy-arn", "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore")
    aws("iam", "put-role-policy", "--role-name", role, "--policy-name", "read-releases",
        "--policy-document", json.dumps({"Version": "2012-10-17", "Statement": [
            {"Effect": "Allow", "Action": "s3:GetObject", "Resource": f"arn:aws:s3:::{b}/releases/*"}]}))
    if not aws("iam", "get-instance-profile", "--instance-profile-name", role, check=False):
        aws("iam", "create-instance-profile", "--instance-profile-name", role)
        aws("iam", "add-role-to-instance-profile", "--instance-profile-name", role, "--role-name", role)
        time.sleep(12)                                       # let the new profile propagate
    print("role:", role)

    vpc = aws("ec2", "describe-vpcs", "--filters", "Name=is-default,Values=true")["Vpcs"][0]["VpcId"]
    sgs = aws("ec2", "describe-security-groups", "--filters", f"Name=group-name,Values={NAME}",
              f"Name=vpc-id,Values={vpc}")["SecurityGroups"]
    if sgs:
        sg = sgs[0]["GroupId"]
    else:
        sg = aws("ec2", "create-security-group", "--group-name", NAME, "--vpc-id", vpc,
                 "--description", "Sentinel Vision backend: HTTP from CloudFront only")["GroupId"]
        pl = aws("ec2", "describe-managed-prefix-lists", "--filters",
                 "Name=prefix-list-name,Values=com.amazonaws.global.cloudfront.origin-facing")["PrefixLists"][0]["PrefixListId"]
        aws("ec2", "authorize-security-group-ingress", "--group-id", sg, "--ip-permissions", json.dumps(
            [{"IpProtocol": "tcp", "FromPort": 80, "ToPort": 80,
              "PrefixListIds": [{"PrefixListId": pl, "Description": "CloudFront to origin"}]}]))
    print("firewall:", sg)

    inst = find_instance()
    if not inst:
        user_data = ("#!/bin/bash\nset -e\ndnf install -y docker\nsystemctl enable --now docker\n"
                     "mkdir -p /srv/sentinel/data\nchown 10001:10001 /srv/sentinel/data\n")
        ud = Path(tempfile.mkstemp(suffix=".sh")[1])
        ud.write_text(user_data)
        subnets = aws("ec2", "describe-subnets", "--filters", f"Name=vpc-id,Values={vpc}",
                      "Name=default-for-az,Values=true")["Subnets"]
        # Capacity varies by zone: try every zone, ARM first (cheaper), then x86.
        for itype, arch in ((INSTANCE_TYPE, "arm64"), ("t3.small", "x86_64")):
            ami = aws("ssm", "get-parameter", "--name",
                      f"/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-{arch}")["Parameter"]["Value"]
            for sn in sorted(subnets, key=lambda x: x["AvailabilityZone"]):
                r = subprocess.run(["aws", "ec2", "run-instances", "--region", REGION, "--output", "json",
                                    "--image-id", ami, "--instance-type", itype, "--count", "1",
                                    "--subnet-id", sn["SubnetId"], "--iam-instance-profile", f"Name={role}",
                                    "--security-group-ids", sg,
                                    "--metadata-options", "HttpTokens=required,HttpEndpoint=enabled",
                                    "--block-device-mappings", json.dumps([{"DeviceName": "/dev/xvda", "Ebs": {
                                        "VolumeSize": DISK_GB, "VolumeType": "gp3", "Encrypted": True,
                                        "DeleteOnTermination": True}}]),
                                    "--user-data", f"file://{ud}", "--tag-specifications", tags("instance"),
                                    tags("volume")], capture_output=True, text=True)
                if r.returncode == 0:
                    inst = json.loads(r.stdout)["Instances"][0]
                    print(f"creating server {inst['InstanceId']} ({itype}, {sn['AvailabilityZone']})", flush=True)
                    break
                print(f"no {itype} in {sn['AvailabilityZone']}: {r.stderr.strip()[-90:]}", flush=True)
            if inst:
                break
        if not inst:
            raise SystemExit("No capacity for a small server in Mumbai right now; try again later.")
        aws("ec2", "wait", "instance-running", "--instance-ids", inst["InstanceId"])
    iid = inst["InstanceId"]

    addrs = aws("ec2", "describe-addresses", "--filters", f"Name=tag:Name,Values={NAME}")["Addresses"]
    if not addrs:
        alloc = aws("ec2", "allocate-address", "--domain", "vpc", "--tag-specifications", tags("elastic-ip"))["AllocationId"]
    else:
        alloc = addrs[0]["AllocationId"]
    if not addrs or addrs[0].get("InstanceId") != iid:
        aws("ec2", "associate-address", "--instance-id", iid, "--allocation-id", alloc)
    print("waiting for Systems Manager to reach the server…", flush=True)
    for _ in range(60):
        info = aws("ssm", "describe-instance-information", "--filters", f"Key=InstanceIds,Values={iid}")
        if info.get("InstanceInformationList") and info["InstanceInformationList"][0]["PingStatus"] == "Online":
            break
        time.sleep(10)
    else:
        raise SystemExit("The server never checked in with Systems Manager.")
    status()


# ---------------------------------------------------------------------------------------------- deploy

def run_on_server(script, timeout=900):
    iid = find_instance()["InstanceId"]
    cmd = aws("ssm", "send-command", "--instance-ids", iid, "--document-name", "AWS-RunShellScript",
              "--timeout-seconds", str(timeout), "--parameters",
              json.dumps({"commands": script.splitlines(), "executionTimeout": [str(timeout)]}))["Command"]["CommandId"]
    while True:
        time.sleep(5)
        r = aws("ssm", "get-command-invocation", "--command-id", cmd, "--instance-id", iid, check=False)
        if r.get("Status") in ("Success", "Failed", "Cancelled", "TimedOut"):
            print(r.get("StandardOutputContent", "")[-3000:])
            if r["Status"] != "Success":
                print(r.get("StandardErrorContent", "")[-3000:])
                raise SystemExit(f"Server command {r['Status']}.")
            return r


def deploy():
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tgz = Path(tempfile.mkdtemp()) / f"{stamp}.tar.gz"
    with tarfile.open(tgz, "w:gz") as t:
        for item in SHIP:
            t.add(HERE / item, arcname=item, filter=lambda ti: None if "__pycache__" in ti.name else ti)
    key = f"releases/{stamp}.tar.gz"
    subprocess.run(["aws", "s3", "cp", str(tgz), f"s3://{bucket()}/{key}", "--region", REGION, "--quiet"], check=True)
    print("uploaded", key, flush=True)
    run_on_server(f"""set -e
rm -rf /tmp/sv-release && mkdir -p /tmp/sv-release && cd /tmp/sv-release
aws s3 cp s3://{bucket()}/{key} app.tgz --region {REGION} --only-show-errors
tar xzf app.tgz
docker build -q -t {NAME}:{stamp} -t {NAME}:latest .
echo '== backend tests inside the new image'
docker run --rm {NAME}:{stamp} python3 tests/test_backend.py | tail -1
docker rm -f sentinel >/dev/null 2>&1 || true
docker run -d --name sentinel --restart unless-stopped -p 80:8000 -v /srv/sentinel/data:/data \\
  -e SITE_BANNER='{SITE_BANNER}' -e HOSTED_ON='an AWS server in Mumbai' -e SECONDS_PER_STAGE=1.2 {NAME}:{stamp}
for i in $(seq 1 20); do curl -fsS http://127.0.0.1/healthz && break; sleep 2; done
echo; echo "== running {stamp}"
docker image prune -f >/dev/null""")


# ---------------------------------------------------------------------------------------------- CloudFront

def _switch(to_server):
    got = aws("cloudfront", "get-distribution-config", "--id", DISTRIBUTION, region=None)
    cfg, etag = got["DistributionConfig"], got["ETag"]
    origins = cfg["Origins"]["Items"]
    if to_server:
        dns = find_instance()["PublicDnsName"]
        if not dns:
            raise SystemExit("The server has no public DNS name yet.")
        origins = [o for o in origins if o["Id"] != "backend-server"] + [{
            "Id": "backend-server", "DomainName": dns, "OriginPath": "", "CustomHeaders": {"Quantity": 0},
            "CustomOriginConfig": {"HTTPPort": 80, "HTTPSPort": 443, "OriginProtocolPolicy": "http-only",
                                   "OriginSslProtocols": {"Quantity": 1, "Items": ["TLSv1.2"]},
                                   "OriginReadTimeout": 60, "OriginKeepaliveTimeout": 5},
            "ConnectionAttempts": 3, "ConnectionTimeout": 10}]
        cfg["Origins"] = {"Quantity": len(origins), "Items": origins}
        cfg["DefaultCacheBehavior"]["TargetOriginId"] = "backend-server"
        cfg["DefaultCacheBehavior"]["OriginRequestPolicyId"] = ALL_VIEWER
    else:
        cfg["DefaultCacheBehavior"]["TargetOriginId"] = "lambda-url"
        cfg["DefaultCacheBehavior"]["OriginRequestPolicyId"] = ALL_VIEWER_EXCEPT_HOST
    aws("cloudfront", "update-distribution", "--id", DISTRIBUTION, "--if-match", etag,
        "--distribution-config", json.dumps(cfg), region=None)
    print("CloudFront now sends sentinel.sarbananda.tech to", "the server" if to_server else "the Lambda demo",
          "— waiting for the change to roll out…", flush=True)
    subprocess.run(["aws", "cloudfront", "wait", "distribution-deployed", "--id", DISTRIBUTION])
    print("rolled out")


# ---------------------------------------------------------------------------------------------- protection

def protect():
    iid = find_instance()["InstanceId"]
    roles = iam("get-role", "--role-name", "AWSDataLifecycleManagerDefaultRole", check=False)
    if not roles:
        aws("dlm", "create-default-role", "--resource-type", "snapshot")
        time.sleep(10)
    role_arn = aws("iam", "get-role", "--role-name", "AWSDataLifecycleManagerDefaultRole")["Role"]["Arn"]
    existing = [p for p in aws("dlm", "get-lifecycle-policies").get("Policies", []) if p.get("Description") == NAME]
    if not existing:
        aws("dlm", "create-lifecycle-policy", "--description", NAME, "--state", "ENABLED",
            "--execution-role-arn", role_arn, "--policy-details", json.dumps({
                "ResourceTypes": ["VOLUME"], "TargetTags": [{"Key": "Backup", "Value": NAME}],
                "Schedules": [{"Name": "daily-3-days", "CreateRule": {"Interval": 24, "IntervalUnit": "HOURS",
                                                                     "Times": ["21:30"]},
                               "RetainRule": {"Count": 3}, "CopyTags": True}]}))
    for name, metric, action in (
            (f"{NAME}-recover", "StatusCheckFailed_System", f"arn:aws:automate:{REGION}:ec2:recover"),
            (f"{NAME}-reboot", "StatusCheckFailed_Instance", f"arn:aws:automate:{REGION}:ec2:reboot")):
        aws("cloudwatch", "put-metric-alarm", "--alarm-name", name, "--namespace", "AWS/EC2", "--metric-name", metric,
            "--dimensions", f"Name=InstanceId,Value={iid}", "--statistic", "Maximum", "--period", "60",
            "--evaluation-periods", "3", "--threshold", "1", "--comparison-operator", "GreaterThanOrEqualToThreshold",
            "--alarm-actions", action)
    print("daily snapshots at 03:00 IST (kept 3) and recover/reboot alarms are on")


def status():
    inst = find_instance()
    cf = aws("cloudfront", "get-distribution-config", "--id", DISTRIBUTION, region=None)["DistributionConfig"]
    print(json.dumps({"server": inst and {"id": inst["InstanceId"], "state": inst["State"]["Name"],
                                          "type": inst["InstanceType"], "public_dns": inst.get("PublicDnsName")},
                      "sentinel.sarbananda.tech_goes_to": cf["DefaultCacheBehavior"]["TargetOriginId"]}, indent=2))


def check():
    """Pages load through CloudFront, a 4 MB upload reaches the backend (to a case that doesn't exist, so nothing
    is stored), and the server can't be reached directly."""
    import io
    import urllib.error
    import urllib.request
    base, ok = "https://sentinel.sarbananda.tech", True
    for path in ("/healthz", "/", "/settings", "/manifest.webmanifest", "/favicon.ico"):
        try:
            code = urllib.request.urlopen(base + path, timeout=20).status
        except urllib.error.HTTPError as e:
            code = e.code
        ok &= code == 200
        print(path, code)
    boundary = "svcheck"
    payload = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"probe.jpg\"\r\n"
               "Content-Type: image/jpeg\r\n\r\n").encode() + b"\xff" * (4 * 1024 * 1024) + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(base + "/api/cases/CASE-999999/staging", data=payload, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        code = urllib.request.urlopen(req, timeout=60).status
    except urllib.error.HTTPError as e:
        code = e.code
    ok &= code == 404
    print("4 MB upload reaches the backend:", code == 404, f"({code})")
    dns = find_instance()["PublicDnsName"]
    try:
        urllib.request.urlopen(f"http://{dns}/healthz", timeout=5)
        direct = False
    except Exception:
        direct = True
    ok &= direct
    print("server closed to direct access:", direct)
    print("LIVE OK" if ok else "LIVE CHECK FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    actions = {"setup": setup, "deploy": deploy, "point": lambda: _switch(True), "rollback": lambda: _switch(False),
               "protect": protect, "status": status, "check": check}
    actions[sys.argv[1] if len(sys.argv) > 1 else "status"]()
