{{- define "vn-legal-validity.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "vn-legal-validity.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{- define "vn-legal-validity.selectorLabels" -}}
app.kubernetes.io/name: {{ include "vn-legal-validity.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "vn-legal-validity.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{ include "vn-legal-validity.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{- define "vn-legal-validity.image" -}}
{{- if .Values.image.digest }}
{{- printf "%s@%s" .Values.image.repository .Values.image.digest }}
{{- else }}
{{- printf "%s:%s" .Values.image.repository (default .Chart.AppVersion .Values.image.tag) }}
{{- end }}
{{- end }}

{{- define "vn-legal-validity.packEnv" -}}
- name: VN_LEGAL_VALIDITY_PACK
  value: {{ printf "%s/%s" .Values.pack.mountPath .Values.pack.name | quote }}
{{- if .Values.auth.existingSecret }}
- name: VN_LEGAL_VALIDITY_API_TOKENS_FILE
  value: /etc/vn-legal-validity/tokens/{{ .Values.auth.key }}
{{- end }}
{{- with .Values.extraEnv }}
{{ toYaml . }}
{{- end }}
{{- end }}

{{- define "vn-legal-validity.packMounts" -}}
- name: pack
  mountPath: {{ .Values.pack.mountPath }}
  readOnly: true
- name: tmp
  mountPath: /tmp
{{- if .Values.auth.existingSecret }}
- name: tokens
  mountPath: /etc/vn-legal-validity/tokens
  readOnly: true
{{- end }}
{{- end }}

{{- define "vn-legal-validity.lifecycle" -}}
{{- if gt (int .Values.preStopSleepSeconds) 0 }}
lifecycle:
  preStop:
    exec:
      command: ["sleep", "{{ .Values.preStopSleepSeconds }}"]
{{- end }}
{{- end }}
