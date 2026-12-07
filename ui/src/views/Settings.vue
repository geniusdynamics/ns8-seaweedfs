<!--
  Copyright (C) 2022 Nethesis S.r.l.
  Copyright (C) 2026 Genius Dynamics
  SPDX-License-Identifier: GPL-3.0-or-later
-->
<template>
  <cv-grid fullWidth>
    <cv-row>
      <cv-column class="page-title">
        <h2>{{ $t("settings.title") }}</h2>
      </cv-column>
    </cv-row>
    <cv-row v-if="error.getConfiguration">
      <cv-column>
        <NsInlineNotification
          kind="error"
          :title="$t('action.get-configuration')"
          :description="error.getConfiguration"
          :showCloseButton="false"
        />
      </cv-column>
    </cv-row>
    <cv-row>
      <cv-column>
        <cv-tile light>
          <cv-skeleton-text
            v-if="loading.getConfiguration"
            :paragraph="true"
            :line-count="8"
          ></cv-skeleton-text>
          <cv-form v-else @submit.prevent="configureModule">
            <!-- S3 endpoint -->
            <h4 class="mg-bottom-md">{{ $t("settings.s3_service") }}</h4>
            <p class="mg-bottom-md">
              {{ $t("settings.s3_service_description") }}
            </p>
            <NsInlineNotification
              v-if="config.configured"
              kind="info"
              :title="$t('settings.cluster_endpoint')"
              :description="
                $t('settings.cluster_endpoint_description', {
                  endpoint: config.endpoint,
                  region: config.region,
                })
              "
              :showCloseButton="false"
            />
            <NsToggle
              value="publicS3"
              :label="$t('settings.public_s3')"
              v-model="publicS3"
              :disabled="loading.configureModule"
              class="mg-bottom"
            >
              <template #tooltip>{{
                $t("settings.public_s3_tooltip")
              }}</template>
              <template slot="text-left">{{
                $t("settings.disabled")
              }}</template>
              <template slot="text-right">{{
                $t("settings.enabled")
              }}</template>
            </NsToggle>
            <template v-if="publicS3">
              <NsTextInput
                :label="$t('settings.s3_host')"
                placeholder="s3.example.org"
                v-model.trim="form.s3_host"
                :invalid-message="$t(error.s3_host)"
                :disabled="loading.configureModule"
                ref="s3_host"
              />
              <NsToggle
                value="s3LetsEncrypt"
                :label="core.$t('apps_lets_encrypt.request_https_certificate')"
                v-model="form.s3_lets_encrypt"
                :disabled="loading.configureModule"
                class="mg-bottom"
              >
                <template slot="text-left">{{
                  $t("settings.disabled")
                }}</template>
                <template slot="text-right">{{
                  $t("settings.enabled")
                }}</template>
              </NsToggle>
              <NsToggle
                value="s3Http2https"
                :label="$t('settings.http_to_https')"
                v-model="form.s3_http2https"
                :disabled="loading.configureModule"
                class="mg-bottom"
              >
                <template slot="text-left">{{
                  $t("settings.disabled")
                }}</template>
                <template slot="text-right">{{
                  $t("settings.enabled")
                }}</template>
              </NsToggle>
            </template>
            <NsToggle
              value="iceberg"
              :label="$t('settings.iceberg')"
              v-model="form.iceberg"
              :disabled="loading.configureModule"
              class="mg-bottom"
            >
              <template #tooltip>{{ $t("settings.iceberg_tooltip") }}</template>
              <template slot="text-left">{{
                $t("settings.disabled")
              }}</template>
              <template slot="text-right">{{
                $t("settings.enabled")
              }}</template>
            </NsToggle>

            <!-- storage -->
            <h4 class="mg-bottom-md">{{ $t("settings.storage") }}</h4>
            <NsTextInput
              type="number"
              :label="$t('settings.volume_size_limit_mb')"
              :helper-text="$t('settings.volume_size_limit_mb_helper')"
              v-model.number="form.volume_size_limit_mb"
              :invalid-message="$t(error.volume_size_limit_mb)"
              :disabled="loading.configureModule"
              ref="volume_size_limit_mb"
            />
            <NsTextInput
              type="number"
              :label="$t('settings.min_free_space_percent')"
              :helper-text="$t('settings.min_free_space_percent_helper')"
              v-model.number="form.min_free_space_percent"
              :invalid-message="$t(error.min_free_space_percent)"
              :disabled="loading.configureModule"
              ref="min_free_space_percent"
            />
            <p class="mg-bottom-md helper">
              {{ $t("settings.replication_helper") }}
            </p>

            <!-- admin dashboard -->
            <h4 class="mg-bottom-md">{{ $t("settings.admin_ui") }}</h4>
            <p class="mg-bottom-md">
              {{ $t("settings.admin_ui_description") }}
            </p>
            <NsToggle
              value="adminUi"
              :label="$t('settings.admin_ui_enabled')"
              v-model="form.admin_ui"
              :disabled="loading.configureModule"
              class="mg-bottom"
            >
              <template slot="text-left">{{
                $t("settings.disabled")
              }}</template>
              <template slot="text-right">{{
                $t("settings.enabled")
              }}</template>
            </NsToggle>
            <template v-if="form.admin_ui">
              <NsTextInput
                :label="$t('settings.ui_host')"
                placeholder="seaweedfs.example.org"
                v-model.trim="form.ui_host"
                :invalid-message="$t(error.ui_host)"
                :disabled="loading.configureModule"
                ref="ui_host"
              />
              <NsToggle
                value="uiLetsEncrypt"
                :label="core.$t('apps_lets_encrypt.request_https_certificate')"
                v-model="form.ui_lets_encrypt"
                :disabled="loading.configureModule"
                class="mg-bottom"
              >
                <template slot="text-left">{{
                  $t("settings.disabled")
                }}</template>
                <template slot="text-right">{{
                  $t("settings.enabled")
                }}</template>
              </NsToggle>
              <NsComboBox
                v-model="form.oidc_provider"
                :title="$t('settings.oidc_provider')"
                :label="$t('settings.choose')"
                :options="providerOptions"
                :invalid-message="$t(error.oidc_provider)"
                :disabled="loading.configureModule"
                :auto-filter="true"
                :auto-highlight="true"
                class="mg-bottom"
                ref="oidc_provider"
              />
              <template v-if="isIdpProvider">
                <NsComboBox
                  v-model="form.oidc_domain"
                  :title="$t('settings.oidc_domain')"
                  :label="$t('settings.choose')"
                  :helper-text="$t('settings.oidc_domain_helper')"
                  :options="domainOptions"
                  :invalid-message="$t(error.oidc_domain)"
                  :disabled="loading.configureModule"
                  :auto-filter="true"
                  :auto-highlight="true"
                  class="mg-bottom"
                  ref="oidc_domain"
                />
              </template>
              <template v-if="form.oidc_provider === 'manual'">
                <NsInlineNotification
                  v-if="redirectUri"
                  kind="info"
                  :title="$t('settings.redirect_uri')"
                  :description="redirectUri"
                  :showCloseButton="false"
                />
                <NsTextInput
                  :label="$t('settings.oidc_issuer')"
                  placeholder="https://sso.example.org/realms/example"
                  v-model.trim="form.oidc_issuer"
                  :invalid-message="$t(error.oidc_issuer)"
                  :disabled="loading.configureModule"
                  ref="oidc_issuer"
                />
                <NsTextInput
                  :label="$t('settings.oidc_client_id')"
                  v-model.trim="form.oidc_client_id"
                  :invalid-message="$t(error.oidc_client_id)"
                  :disabled="loading.configureModule"
                  ref="oidc_client_id"
                />
                <NsTextInput
                  type="password"
                  :label="$t('settings.oidc_client_secret')"
                  :helper-text="
                    config.oidc_client_secret_set
                      ? $t('settings.oidc_client_secret_set')
                      : ''
                  "
                  v-model="oidcClientSecret"
                  :invalid-message="$t(error.oidc_client_secret)"
                  :disabled="loading.configureModule"
                  autocomplete="new-password"
                  ref="oidc_client_secret"
                />
              </template>
              <NsTextInput
                :label="$t('settings.oidc_allowed_groups')"
                :helper-text="$t('settings.oidc_allowed_groups_helper')"
                placeholder="storage-admins"
                v-model.trim="allowedGroups"
                :invalid-message="$t(error.oidc_allowed_groups)"
                :disabled="loading.configureModule"
                ref="oidc_allowed_groups"
              />
              <NsInlineNotification
                v-if="!allowedGroups"
                kind="warning"
                :title="$t('settings.no_groups_warning')"
                :description="$t('settings.no_groups_warning_description')"
                :showCloseButton="false"
              />
            </template>

            <!-- server-side encryption -->
            <h4 class="mg-bottom-md">{{ $t("settings.kms") }}</h4>
            <p class="mg-bottom-md">
              {{ $t("settings.kms_description") }}
            </p>
            <NsToggle
              value="kmsEnabled"
              :label="$t('settings.kms_enabled')"
              v-model="form.kms_enabled"
              :disabled="loading.configureModule"
              class="mg-bottom"
            >
              <template #tooltip>{{ $t("settings.kms_tooltip") }}</template>
              <template slot="text-left">{{
                $t("settings.disabled")
              }}</template>
              <template slot="text-right">{{
                $t("settings.enabled")
              }}</template>
            </NsToggle>
            <template v-if="form.kms_enabled">
              <NsComboBox
                v-model="form.kms_openbao"
                :title="$t('settings.kms_openbao')"
                :label="$t('settings.choose')"
                :options="openbaoOptions"
                :invalid-message="$t(error.kms_openbao)"
                :disabled="loading.configureModule"
                :auto-filter="true"
                :auto-highlight="true"
                class="mg-bottom"
                ref="kms_openbao"
              />
              <NsToggle
                value="kmsDefaultEncryption"
                :label="$t('settings.kms_default_encryption')"
                v-model="form.kms_default_encryption"
                :disabled="loading.configureModule"
                class="mg-bottom"
              >
                <template #tooltip>{{
                  $t("settings.kms_default_encryption_tooltip")
                }}</template>
                <template slot="text-left">{{
                  $t("settings.disabled")
                }}</template>
                <template slot="text-right">{{
                  $t("settings.enabled")
                }}</template>
              </NsToggle>
              <NsInlineNotification
                v-if="config.kms_enabled && kmsNotice"
                :kind="kmsNotice.kind"
                :title="$t('settings.kms_status_' + config.kms_status)"
                :description="kmsNotice.description"
                :showCloseButton="false"
              />
              <NsButton
                v-if="config.kms_enabled && config.kms_status !== 'active'"
                kind="secondary"
                :loading="loading.requestKmsAccess"
                :disabled="loading.requestKmsAccess || loading.configureModule"
                class="mg-bottom"
                @click.prevent="requestKmsAccess"
                >{{ $t("settings.kms_request_access") }}</NsButton
              >
              <NsInlineNotification
                kind="warning"
                :title="$t('settings.kms_backup_title')"
                :description="$t('settings.kms_backup_description')"
                :showCloseButton="false"
              />
            </template>
            <NsInlineNotification
              v-else-if="config.kms_enabled"
              kind="warning"
              :title="$t('settings.kms_disable_title')"
              :description="$t('settings.kms_disable_description')"
              :showCloseButton="false"
            />

            <NsInlineNotification
              v-if="error.configureModule"
              kind="error"
              :title="$t('action.configure-module')"
              :description="error.configureModule"
              :showCloseButton="false"
            />
            <NsInlineNotification
              v-if="validationErrorDetails.length"
              kind="error"
              :title="core.$t('apps_lets_encrypt.cannot_obtain_certificate')"
              :showCloseButton="false"
            >
              <template #description>
                <div
                  v-for="(detail, index) in validationErrorDetails"
                  :key="index"
                >
                  {{ detail }}
                </div>
              </template>
            </NsInlineNotification>
            <NsButton
              kind="primary"
              :icon="Save20"
              :loading="loading.configureModule"
              :disabled="loading.getConfiguration || loading.configureModule"
              >{{ $t("settings.save") }}</NsButton
            >
          </cv-form>
        </cv-tile>
      </cv-column>
    </cv-row>
  </cv-grid>
</template>

<script>
import { mapState } from "vuex";
import {
  QueryParamService,
  UtilService,
  TaskService,
  IconService,
  PageTitleService,
} from "@nethserver/ns8-ui-lib";
import ModuleTask from "../mixins/moduleTask";

const HOST_RE =
  /^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$/;

export default {
  name: "Settings",
  mixins: [
    TaskService,
    IconService,
    UtilService,
    QueryParamService,
    PageTitleService,
    ModuleTask,
  ],
  pageTitle() {
    return this.$t("settings.title") + " - " + this.appName;
  },
  data() {
    return {
      q: {
        page: "settings",
      },
      urlCheckInterval: null,
      config: {
        configured: false,
        endpoint: "",
        region: "us-east-1",
        oidc_providers: [],
        user_domains: [],
        oidc_client_secret_set: false,
        kms_enabled: false,
        kms_status: "disabled",
        kms_error: "",
        kms_key: "",
        kms_key_requested: "",
        kms_openbao_servers: [],
      },
      publicS3: false,
      form: {
        s3_host: "",
        s3_lets_encrypt: false,
        s3_http2https: true,
        iceberg: false,
        volume_size_limit_mb: 1024,
        min_free_space_percent: 5,
        admin_ui: false,
        ui_host: "",
        ui_lets_encrypt: false,
        oidc_provider: "",
        oidc_domain: "",
        oidc_issuer: "",
        oidc_client_id: "",
        kms_enabled: false,
        kms_openbao: "",
        kms_default_encryption: false,
      },
      oidcClientSecret: "",
      allowedGroups: "",
      validationErrorDetails: [],
      loading: {
        getConfiguration: false,
        configureModule: false,
        requestKmsAccess: false,
      },
      error: {
        getConfiguration: "",
        configureModule: "",
        s3_host: "",
        s3_lets_encrypt: "",
        s3_http2https: "",
        iceberg: "",
        volume_size_limit_mb: "",
        min_free_space_percent: "",
        admin_ui: "",
        ui_host: "",
        ui_lets_encrypt: "",
        oidc_provider: "",
        oidc_domain: "",
        oidc_issuer: "",
        oidc_client_id: "",
        oidc_client_secret: "",
        oidc_allowed_groups: "",
        kms_openbao: "",
      },
    };
  },
  computed: {
    ...mapState(["instanceName", "core", "appName"]),
    providerOptions() {
      const options = this.config.oidc_providers.map((p) => ({
        name: p.module_id,
        value: p.module_id,
        label: p.ui_name
          ? `${p.ui_name} (${p.module_id})`
          : `${p.module_id}${p.host ? " - " + p.host : ""}`,
      }));
      options.push({
        name: "manual",
        value: "manual",
        label: this.$t("settings.oidc_manual"),
      });
      return options;
    },
    domainOptions() {
      return this.config.user_domains.map((d) => ({
        name: d,
        value: d,
        label: d,
      }));
    },
    isIdpProvider() {
      return !!this.form.oidc_provider && this.form.oidc_provider !== "manual";
    },
    openbaoOptions() {
      return (this.config.kms_openbao_servers || []).map((o) => ({
        name: o.module_id,
        value: o.module_id,
        label: o.ui_name ? `${o.ui_name} (${o.module_id})` : o.module_id,
      }));
    },
    kmsNotice() {
      const c = this.config;
      const params = {
        module: this.instanceName,
        openbao: c.kms_openbao,
        key: c.kms_key || c.kms_key_requested,
      };
      let notice = null;
      if (c.kms_status === "active") {
        notice = {
          kind: "success",
          description: this.$t("settings.kms_active_description", params),
        };
      } else if (c.kms_status === "pending") {
        notice = {
          kind: "info",
          description: this.$t("settings.kms_pending_description", params),
        };
      } else if (
        ["transit_pending", "revoked", "unavailable"].includes(c.kms_status)
      ) {
        notice = {
          kind: c.kms_status === "unavailable" ? "error" : "warning",
          description: this.$t(
            "settings.kms_" + c.kms_status + "_description",
            params
          ),
        };
      }
      if (notice && c.kms_error) {
        notice.description +=
          " " +
          this.$t("settings.kms_last_error", {
            error: this.$t("settings.kms_error_" + c.kms_error),
          });
      }
      return notice;
    },
    redirectUri() {
      return this.form.ui_host
        ? `https://${this.form.ui_host}/oauth2/callback`
        : "";
    },
  },
  created() {
    this.getConfiguration();
  },
  beforeRouteEnter(to, from, next) {
    next((vm) => {
      vm.watchQueryData(vm);
      vm.urlCheckInterval = vm.initUrlBindingForApp(vm, vm.q.page);
    });
  },
  beforeRouteLeave(to, from, next) {
    clearInterval(this.urlCheckInterval);
    next();
  },
  methods: {
    async getConfiguration() {
      this.loading.getConfiguration = true;
      this.error.getConfiguration = "";
      try {
        const config = await this.runModuleTask("get-configuration");
        this.config = config;
        for (const key of Object.keys(this.form)) {
          if (key in config) {
            this.form[key] = config[key];
          }
        }
        this.publicS3 = !!config.s3_host;
        this.allowedGroups = (config.oidc_allowed_groups || []).join(", ");
        this.oidcClientSecret = "";
      } catch (e) {
        this.error.getConfiguration = e.message;
      }
      this.loading.getConfiguration = false;
    },
    groupsList() {
      return this.allowedGroups
        .split(",")
        .map((g) => g.trim())
        .filter((g) => g);
    },
    validateConfigureModule() {
      this.clearErrors(this);
      this.validationErrorDetails = [];
      const fail = (field, message) => {
        if (!this.error[field]) {
          this.error[field] = message;
        }
        if (ok) {
          this.focusElement(field);
        }
        ok = false;
      };
      let ok = true;
      if (this.publicS3 && !HOST_RE.test(this.form.s3_host)) {
        fail("s3_host", "settings.host_format");
      }
      const size = this.form.volume_size_limit_mb;
      if (!Number.isInteger(size) || size < 100 || size > 30000) {
        fail("volume_size_limit_mb", "settings.volume_size_limit_mb_range");
      }
      const free = this.form.min_free_space_percent;
      if (!Number.isInteger(free) || free < 1 || free > 50) {
        fail("min_free_space_percent", "settings.min_free_space_percent_range");
      }
      if (this.form.kms_enabled && !this.form.kms_openbao) {
        fail("kms_openbao", "common.required");
      }
      if (this.form.admin_ui) {
        if (!HOST_RE.test(this.form.ui_host)) {
          fail("ui_host", "settings.host_format");
        }
        if (!this.form.oidc_provider) {
          fail("oidc_provider", "common.required");
        }
        if (this.isIdpProvider && !this.form.oidc_domain) {
          fail("oidc_domain", "common.required");
        }
        if (this.form.oidc_provider === "manual") {
          if (!/^https?:\/\/\S+$/.test(this.form.oidc_issuer)) {
            fail("oidc_issuer", "settings.oidc_issuer_format");
          }
          if (!this.form.oidc_client_id) {
            fail("oidc_client_id", "common.required");
          }
          if (!this.oidcClientSecret && !this.config.oidc_client_secret_set) {
            fail("oidc_client_secret", "common.required");
          }
        }
        if (this.groupsList().some((g) => /\s/.test(g))) {
          fail("oidc_allowed_groups", "settings.groups_format");
        }
      }
      return ok;
    },
    async requestKmsAccess() {
      this.loading.requestKmsAccess = true;
      this.error.configureModule = "";
      try {
        const kms = await this.runModuleTask("request-kms-access");
        this.config = { ...this.config, ...kms };
      } catch (e) {
        this.error.configureModule = e.validationErrors
          ? this.$t("settings." + e.validationErrors[0].error)
          : e.message;
      }
      this.loading.requestKmsAccess = false;
    },
    async configureModule() {
      if (!this.validateConfigureModule()) {
        return;
      }
      this.loading.configureModule = true;
      this.error.configureModule = "";
      const data = {
        ...this.form,
        s3_host: this.publicS3 ? this.form.s3_host : "",
        oidc_allowed_groups: this.groupsList(),
      };
      if (this.oidcClientSecret) {
        data.oidc_client_secret = this.oidcClientSecret;
      }
      try {
        await this.runModuleTask("configure-module", data, {
          title: this.$t("settings.configuring"),
          hidden: false,
        });
        this.getConfiguration();
      } catch (e) {
        if (e.validationErrors) {
          let focused = false;
          for (const v of e.validationErrors) {
            if (v.details) {
              this.validationErrorDetails = v.details
                .split("\n")
                .filter((d) => d.trim() !== "");
            } else if (v.parameter in this.error) {
              this.error[v.parameter] = "settings." + v.error;
              if (!focused) {
                this.focusElement(v.parameter);
                focused = true;
              }
            } else {
              this.error.configureModule = this.$t("settings." + v.error);
            }
          }
        } else {
          this.error.configureModule = e.message;
        }
      }
      this.loading.configureModule = false;
    },
  },
};
</script>

<style scoped lang="scss">
@import "../styles/carbon-utils";

.helper {
  color: $ui-04;
}
</style>
