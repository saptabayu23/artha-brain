#!/usr/bin/env bash
# Artha Centralized Brain - create the pilot VM on Compute Engine.
#
# What it creates (all idempotent: re-running skips what already exists):
#   - VPC network artha-net + subnet artha-subnet (asia-southeast2)
#   - Cloud Router + Cloud NAT, so the VM reaches Google APIs, Docker Hub and Hugging Face
#     without a public IP
#   - Firewall rule: SSH (22) and Streamlit (8501) only from Google IAP (35.235.240.0/20)
#   - VM artha-brain-vm: e2-standard-2 (2 vCPU, 8 GB), Ubuntu 24.04 LTS, 50 GB pd-balanced,
#     no external IP, Shielded VM, runs as the artha-brain-app service account
#     (no JSON key needed on the VM)
#   - Instance schedule: start 08:00, stop 19:00, Monday to Friday, Asia/Jakarta
#
# Prerequisite: the GCP project already exists and has billing linked (see README).
# This script never creates projects and never changes your gcloud default project:
# every command runs against PROJECT_ID only.
#
# Run from Cloud Shell (bash) as a project Owner/Editor:
#   bash create_vm.sh
#   PROJECT_ID=my-other-id bash create_vm.sh   # if the default ID was taken
#
# Override any value with an environment variable, e.g. ZONE=asia-southeast2-b bash ...

set -euo pipefail

PROJECT_ID="${PROJECT_ID:-artha-centralized-brain-poc}"
REGION="${REGION:-asia-southeast2}"            # Jakarta
ZONE="${ZONE:-${REGION}-a}"
NETWORK="${NETWORK:-artha-net}"
SUBNET="${SUBNET:-artha-subnet}"
SUBNET_RANGE="${SUBNET_RANGE:-10.10.0.0/24}"
ROUTER="${ROUTER:-artha-router}"
NAT="${NAT:-artha-nat}"
VM_NAME="${VM_NAME:-artha-brain-vm}"
MACHINE_TYPE="${MACHINE_TYPE:-e2-standard-2}"
DISK_SIZE="${DISK_SIZE:-50GB}"
SA_NAME="${SA_NAME:-artha-brain-app}"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
SCHEDULE="${SCHEDULE:-artha-office-hours}"
START_CRON="${START_CRON:-0 8 * * 1-5}"
STOP_CRON="${STOP_CRON:-0 19 * * 1-5}"
TIMEZONE="${TIMEZONE:-Asia/Jakarta}"
IAP_RANGE="35.235.240.0/20"

# Access scopes: the VM's token is limited to these, whatever IAM allows.
SCOPES="https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/drive.readonly,https://www.googleapis.com/auth/spreadsheets.readonly"

step() { printf '\n== %s\n' "$*"; }
exists() { "$@" >/dev/null 2>&1; }

# Scope every gcloud call in this script to PROJECT_ID without touching the active
# configuration (so other projects, e.g. demo projects, stay as they are).
export CLOUDSDK_CORE_PROJECT="$PROJECT_ID"

if ! PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)' 2>/dev/null); then
  echo "Project '$PROJECT_ID' not found or not accessible. Create it first (README: 'Create the GCP project')."
  exit 1
fi
if [ "$(gcloud billing projects describe "$PROJECT_ID" --format='value(billingEnabled)' 2>/dev/null)" != "True" ]; then
  echo "Billing is not enabled on '$PROJECT_ID'. Link a billing account first."
  exit 1
fi
echo "Target project: $PROJECT_ID ($PROJECT_NUMBER)"
read -r -p "Continue creating resources in this project? [y/N] " answer
[ "$answer" = "y" ] || [ "$answer" = "Y" ] || { echo "Aborted."; exit 1; }

step "Enabling APIs (compute, iap)"
gcloud services enable compute.googleapis.com iap.googleapis.com

step "Service account $SA_EMAIL"
if ! exists gcloud iam service-accounts describe "$SA_EMAIL"; then
  gcloud iam service-accounts create "$SA_NAME" --display-name="Artha Brain App"
fi
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${SA_EMAIL}" --role="roles/aiplatform.user" --condition=None >/dev/null
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${SA_EMAIL}" --role="roles/logging.logWriter" --condition=None >/dev/null

step "Network $NETWORK / $SUBNET"
exists gcloud compute networks describe "$NETWORK" || \
  gcloud compute networks create "$NETWORK" --subnet-mode=custom
exists gcloud compute networks subnets describe "$SUBNET" --region="$REGION" || \
  gcloud compute networks subnets create "$SUBNET" --network="$NETWORK" --region="$REGION" \
    --range="$SUBNET_RANGE" --enable-private-ip-google-access

step "Cloud NAT (outbound only)"
exists gcloud compute routers describe "$ROUTER" --region="$REGION" || \
  gcloud compute routers create "$ROUTER" --network="$NETWORK" --region="$REGION"
exists gcloud compute routers nats describe "$NAT" --router="$ROUTER" --region="$REGION" || \
  gcloud compute routers nats create "$NAT" --router="$ROUTER" --region="$REGION" \
    --auto-allocate-nat-external-ips --nat-all-subnet-ip-ranges

step "Firewall: IAP only"
exists gcloud compute firewall-rules describe artha-allow-iap || \
  gcloud compute firewall-rules create artha-allow-iap --network="$NETWORK" \
    --direction=INGRESS --action=ALLOW --rules=tcp:22,tcp:8501 \
    --source-ranges="$IAP_RANGE" --target-tags=artha-brain

step "VM $VM_NAME ($MACHINE_TYPE, $ZONE)"
if ! exists gcloud compute instances describe "$VM_NAME" --zone="$ZONE"; then
  gcloud compute instances create "$VM_NAME" \
    --zone="$ZONE" \
    --machine-type="$MACHINE_TYPE" \
    --subnet="$SUBNET" \
    --no-address \
    --image-family=ubuntu-2404-lts-amd64 --image-project=ubuntu-os-cloud \
    --boot-disk-size="$DISK_SIZE" --boot-disk-type=pd-balanced \
    --shielded-secure-boot --shielded-vtpm --shielded-integrity-monitoring \
    --service-account="$SA_EMAIL" --scopes="$SCOPES" \
    --metadata=enable-oslogin=TRUE \
    --tags=artha-brain \
    --labels=app=artha-brain,env=poc
fi

step "Instance schedule ($START_CRON start / $STOP_CRON stop, $TIMEZONE)"
# The Compute Engine Service Agent needs permission to start and stop VMs.
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:service-${PROJECT_NUMBER}@compute-system.iam.gserviceaccount.com" \
  --role="roles/compute.instanceAdmin.v1" --condition=None >/dev/null
exists gcloud compute resource-policies describe "$SCHEDULE" --region="$REGION" || \
  gcloud compute resource-policies create instance-schedule "$SCHEDULE" --region="$REGION" \
    --vm-start-schedule="$START_CRON" --vm-stop-schedule="$STOP_CRON" --timezone="$TIMEZONE"
if ! gcloud compute instances describe "$VM_NAME" --zone="$ZONE" \
      --format='value(resourcePolicies)' | grep -q "$SCHEDULE"; then
  gcloud compute instances add-resource-policies "$VM_NAME" --zone="$ZONE" \
    --resource-policies="$SCHEDULE"
fi

step "Done"
cat <<EOF
VM:        $VM_NAME ($ZONE), no external IP
SSH:       gcloud compute ssh $VM_NAME --zone=$ZONE --tunnel-through-iap
Bootstrap: gcloud compute scp scripts/gcp/vm_bootstrap.sh $VM_NAME:~ --zone=$ZONE --tunnel-through-iap
           then on the VM: sudo bash ~/vm_bootstrap.sh
Streamlit: gcloud compute start-iap-tunnel $VM_NAME 8501 --local-host-port=localhost:8501 --zone=$ZONE
Stop now:  gcloud compute instances stop $VM_NAME --zone=$ZONE
EOF
