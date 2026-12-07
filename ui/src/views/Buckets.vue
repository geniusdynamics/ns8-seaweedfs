<!--
  Copyright (C) 2026 Genius Dynamics
  SPDX-License-Identifier: GPL-3.0-or-later
-->
<template>
  <cv-grid fullWidth>
    <cv-row>
      <cv-column class="page-title">
        <h2>{{ $t("buckets.title") }}</h2>
      </cv-column>
    </cv-row>
    <!-- clients -->
    <cv-row>
      <cv-column class="page-subtitle">
        <h4>{{ $t("buckets.clients") }}</h4>
      </cv-column>
    </cv-row>
    <cv-row>
      <cv-column>
        <p class="mg-bottom-md">{{ $t("buckets.clients_description") }}</p>
        <NsButton
          kind="secondary"
          :icon="Add20"
          class="mg-bottom-md"
          :disabled="!configured"
          @click="showGrantModal"
          >{{ $t("buckets.create_access_key") }}</NsButton
        >
      </cv-column>
    </cv-row>
    <cv-row v-if="error.listClients">
      <cv-column>
        <NsInlineNotification
          kind="error"
          :title="$t('action.list-clients')"
          :description="error.listClients"
          :showCloseButton="false"
        />
      </cv-column>
    </cv-row>
    <cv-row>
      <cv-column>
        <cv-tile light>
          <cv-skeleton-text
            v-if="loading.listClients"
            :paragraph="true"
            :line-count="3"
          ></cv-skeleton-text>
          <NsEmptyState
            v-else-if="!clients.length"
            :title="$t('buckets.no_clients')"
          >
            <template #description>{{
              $t("buckets.no_clients_description")
            }}</template>
          </NsEmptyState>
          <cv-structured-list v-else>
            <template slot="headings">
              <cv-structured-list-heading>{{
                $t("buckets.client")
              }}</cv-structured-list-heading>
              <cv-structured-list-heading>{{
                $t("buckets.bucket")
              }}</cv-structured-list-heading>
              <cv-structured-list-heading>{{
                $t("buckets.access")
              }}</cv-structured-list-heading>
              <cv-structured-list-heading>{{
                $t("buckets.access_key")
              }}</cv-structured-list-heading>
              <cv-structured-list-heading></cv-structured-list-heading>
            </template>
            <template slot="items">
              <cv-structured-list-item
                v-for="client in clients"
                :key="client.client_id"
              >
                <cv-structured-list-data>{{
                  client.client_id
                }}</cv-structured-list-data>
                <cv-structured-list-data>{{
                  client.bucket
                }}</cv-structured-list-data>
                <cv-structured-list-data>
                  {{ $t("buckets.access_" + client.access) }}
                  <NsTag
                    v-if="client.iceberg"
                    kind="blue"
                    size="sm"
                    :label="$t('buckets.iceberg')"
                  />
                </cv-structured-list-data>
                <cv-structured-list-data class="break-word">{{
                  client.access_key
                }}</cv-structured-list-data>
                <cv-structured-list-data>
                  <NsButton
                    kind="ghost"
                    size="small"
                    :icon="TrashCan20"
                    @click="showRevokeModal(client)"
                    >{{ $t("buckets.revoke") }}</NsButton
                  >
                </cv-structured-list-data>
              </cv-structured-list-item>
            </template>
          </cv-structured-list>
        </cv-tile>
      </cv-column>
    </cv-row>
    <!-- buckets -->
    <cv-row>
      <cv-column class="page-subtitle">
        <h4>{{ $t("buckets.buckets") }}</h4>
      </cv-column>
    </cv-row>
    <cv-row v-if="error.listBuckets">
      <cv-column>
        <NsInlineNotification
          kind="error"
          :title="$t('action.list-buckets')"
          :description="error.listBuckets"
          :showCloseButton="false"
        />
      </cv-column>
    </cv-row>
    <cv-row>
      <cv-column>
        <cv-tile light>
          <cv-skeleton-text
            v-if="loading.listBuckets"
            :paragraph="true"
            :line-count="3"
          ></cv-skeleton-text>
          <NsEmptyState
            v-else-if="!buckets.length"
            :title="$t('buckets.no_buckets')"
          >
            <template #description>{{
              bucketsAvailable
                ? $t("buckets.no_buckets_description")
                : $t("buckets.buckets_unavailable")
            }}</template>
          </NsEmptyState>
          <cv-structured-list v-else>
            <template slot="headings">
              <cv-structured-list-heading>{{
                $t("buckets.bucket")
              }}</cv-structured-list-heading>
              <cv-structured-list-heading>{{
                $t("buckets.size")
              }}</cv-structured-list-heading>
              <cv-structured-list-heading>{{
                $t("buckets.objects")
              }}</cv-structured-list-heading>
              <cv-structured-list-heading>{{
                $t("buckets.used_by")
              }}</cv-structured-list-heading>
              <cv-structured-list-heading v-if="kmsEnabled">{{
                $t("buckets.encryption")
              }}</cv-structured-list-heading>
            </template>
            <template slot="items">
              <cv-structured-list-item
                v-for="bucket in buckets"
                :key="bucket.name"
              >
                <cv-structured-list-data>{{
                  bucket.name
                }}</cv-structured-list-data>
                <cv-structured-list-data>{{
                  bucket.logical_size | byteFormat
                }}</cv-structured-list-data>
                <cv-structured-list-data>{{
                  bucket.objects
                }}</cv-structured-list-data>
                <cv-structured-list-data>{{
                  bucket.clients.join(", ") || "-"
                }}</cv-structured-list-data>
                <cv-structured-list-data v-if="kmsEnabled">{{
                  $t("buckets.encryption_" + (bucket.encryption || "none"))
                }}</cv-structured-list-data>
              </cv-structured-list-item>
            </template>
          </cv-structured-list>
        </cv-tile>
      </cv-column>
    </cv-row>

    <!-- grant modal -->
    <NsModal
      size="default"
      :visible="isGrantModalShown"
      :primary-button-disabled="loading.grantClient"
      @modal-hidden="hideGrantModal"
      @primary-click="grantResult ? hideGrantModal() : grantClient()"
    >
      <template slot="title">{{ $t("buckets.create_access_key") }}</template>
      <template slot="content">
        <div v-if="grantResult">
          <NsInlineNotification
            kind="warning"
            :title="$t('buckets.secret_shown_once')"
            :description="$t('buckets.secret_shown_once_description')"
            :showCloseButton="false"
          />
          <NsCodeSnippet
            :copyTooltip="core.$t('common.copy_to_clipboard')"
            :copy-feedback="core.$t('common.copied_to_clipboard')"
            :feedback-aria-label="core.$t('common.copied_to_clipboard')"
            :wrap-text="true"
            :moreText="core.$t('common.show_more')"
            :lessText="core.$t('common.show_less')"
            hideExpandButton
            >{{ grantSnippet }}</NsCodeSnippet
          >
        </div>
        <cv-form v-else @submit.prevent="grantClient">
          <NsTextInput
            v-model.trim="grant.client_id"
            :label="$t('buckets.client_id')"
            :helper-text="$t('buckets.client_id_helper')"
            :invalid-message="$t(error.client_id)"
            placeholder="duckdb"
            ref="client_id"
          />
          <NsTextInput
            v-model.trim="grant.bucket"
            :label="$t('buckets.bucket')"
            :helper-text="$t('buckets.bucket_helper')"
            :invalid-message="$t(error.bucket)"
            placeholder="kumomta-logs"
            ref="bucket"
          />
          <cv-radio-group
            :legend-text="$t('buckets.access')"
            class="mg-bottom-md"
          >
            <cv-radio-button
              v-model="grant.access"
              value="readwrite"
              :label="$t('buckets.access_readwrite')"
            />
            <cv-radio-button
              v-model="grant.access"
              value="read"
              :label="$t('buckets.access_read')"
            />
          </cv-radio-group>
          <NsToggle
            value="iceberg"
            :label="$t('buckets.iceberg_access')"
            v-model="grant.iceberg"
          >
            <template slot="text-left">{{ $t("settings.disabled") }}</template>
            <template slot="text-right">{{ $t("settings.enabled") }}</template>
          </NsToggle>
          <cv-radio-group
            v-if="kmsEnabled"
            :legend-text="$t('buckets.encryption')"
            class="mg-bottom-md"
          >
            <cv-radio-button
              v-model="grant.encryption"
              value="default"
              :label="
                $t(
                  kmsDefaultEncryption
                    ? 'buckets.encryption_default_kms'
                    : 'buckets.encryption_default_none'
                )
              "
            />
            <cv-radio-button
              v-model="grant.encryption"
              value="kms"
              :label="$t('buckets.encryption_kms')"
              :disabled="!kmsActive"
            />
            <cv-radio-button
              v-model="grant.encryption"
              value="none"
              :label="$t('buckets.encryption_none')"
            />
          </cv-radio-group>
          <NsInlineNotification
            v-if="error.encryption"
            kind="error"
            :title="$t('buckets.encryption')"
            :description="$t(error.encryption)"
            :showCloseButton="false"
          />
          <NsInlineNotification
            v-if="isExistingClient"
            kind="warning"
            :title="$t('buckets.rotate_warning')"
            :description="$t('buckets.rotate_warning_description')"
            :showCloseButton="false"
          />
          <NsInlineNotification
            v-if="error.grantClient"
            kind="error"
            :title="$t('action.grant-client')"
            :description="error.grantClient"
            :showCloseButton="false"
          />
        </cv-form>
      </template>
      <template slot="secondary-button">{{
        grantResult ? $t("common.close") : $t("common.cancel")
      }}</template>
      <template slot="primary-button">{{
        grantResult ? $t("common.done") : $t("buckets.create")
      }}</template>
    </NsModal>

    <!-- revoke modal -->
    <NsModal
      kind="danger"
      size="default"
      :visible="!!revokeTarget"
      :primary-button-disabled="loading.revokeClient"
      @modal-hidden="revokeTarget = null"
      @primary-click="revokeClient"
    >
      <template slot="title">{{ $t("buckets.revoke_title") }}</template>
      <template slot="content">
        <p v-if="revokeTarget" class="mg-bottom-md">
          {{
            $t("buckets.revoke_description", {
              client: revokeTarget.client_id,
              bucket: revokeTarget.bucket,
            })
          }}
        </p>
        <NsInlineNotification
          v-if="error.revokeClient"
          kind="error"
          :title="$t('action.revoke-client')"
          :description="error.revokeClient"
          :showCloseButton="false"
        />
      </template>
      <template slot="secondary-button">{{ $t("common.cancel") }}</template>
      <template slot="primary-button">{{ $t("buckets.revoke") }}</template>
    </NsModal>
  </cv-grid>
</template>

<script>
import { mapState } from "vuex";
import {
  QueryParamService,
  TaskService,
  IconService,
  UtilService,
  PageTitleService,
} from "@nethserver/ns8-ui-lib";
import ModuleTask from "../mixins/moduleTask";

export default {
  name: "Buckets",
  mixins: [
    TaskService,
    QueryParamService,
    IconService,
    UtilService,
    PageTitleService,
    ModuleTask,
  ],
  pageTitle() {
    return this.$t("buckets.title") + " - " + this.appName;
  },
  data() {
    return {
      q: {
        page: "buckets",
      },
      urlCheckInterval: null,
      configured: false,
      endpoint: "",
      clients: [],
      buckets: [],
      bucketsAvailable: true,
      isGrantModalShown: false,
      grant: {
        client_id: "",
        bucket: "",
        access: "read",
        iceberg: false,
        encryption: "default",
      },
      kmsEnabled: false,
      kmsActive: false,
      kmsDefaultEncryption: false,
      grantResult: null,
      revokeTarget: null,
      loading: {
        listClients: false,
        listBuckets: false,
        grantClient: false,
        revokeClient: false,
      },
      error: {
        listClients: "",
        listBuckets: "",
        grantClient: "",
        revokeClient: "",
        client_id: "",
        bucket: "",
        access: "",
        encryption: "",
      },
    };
  },
  computed: {
    ...mapState(["instanceName", "core", "appName"]),
    isExistingClient() {
      return this.clients.some((c) => c.client_id === this.grant.client_id);
    },
    grantSnippet() {
      const g = this.grantResult;
      if (!g) {
        return "";
      }
      const lines = [
        `endpoint:   ${g.endpoint}`,
        g.public_endpoint ? `public:     ${g.public_endpoint}` : "",
        `region:     ${g.region}`,
        `bucket:     ${g.bucket}`,
        `access_key: ${g.access_key}`,
        `secret_key: ${g.secret_key}`,
        "path-style addressing (force_path_style)",
      ];
      return lines.filter((l) => l).join("\n");
    },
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
  created() {
    this.getConfiguration();
    this.listClients();
    this.listBuckets();
  },
  methods: {
    async getConfiguration() {
      try {
        const config = await this.runModuleTask("get-configuration");
        this.configured = config.configured;
        this.endpoint = config.endpoint;
        this.kmsEnabled = !!config.kms_enabled;
        this.kmsActive = config.kms_status === "active";
        this.kmsDefaultEncryption = !!config.kms_default_encryption;
      } catch (e) {
        console.error(e);
      }
    },
    async listClients() {
      this.loading.listClients = true;
      this.error.listClients = "";
      try {
        const output = await this.runModuleTask("list-clients");
        this.clients = output.clients;
      } catch (e) {
        this.error.listClients = e.message || this.$t("error.generic_error");
      }
      this.loading.listClients = false;
    },
    async listBuckets() {
      this.loading.listBuckets = true;
      this.error.listBuckets = "";
      try {
        const output = await this.runModuleTask("list-buckets");
        this.buckets = output.buckets;
        this.bucketsAvailable = output.available;
      } catch (e) {
        this.error.listBuckets = e.message || this.$t("error.generic_error");
      }
      this.loading.listBuckets = false;
    },
    showGrantModal() {
      this.clearErrors(this);
      this.grant = {
        client_id: "",
        bucket: "",
        access: "read",
        iceberg: false,
        encryption: "default",
      };
      this.grantResult = null;
      this.isGrantModalShown = true;
      this.focusElement("client_id");
    },
    hideGrantModal() {
      this.isGrantModalShown = false;
      // forget the secret key
      this.grantResult = null;
    },
    validateGrant() {
      this.clearErrors(this);
      let ok = true;
      if (!/^[a-z][a-z0-9_.-]{0,62}$/.test(this.grant.client_id)) {
        this.error.client_id = "buckets.invalid_client_id";
        this.focusElement("client_id");
        ok = false;
      }
      if (
        this.grant.bucket &&
        !/^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$/.test(this.grant.bucket)
      ) {
        this.error.bucket = "buckets.invalid_bucket_name";
        if (ok) {
          this.focusElement("bucket");
        }
        ok = false;
      }
      return ok;
    },
    async grantClient() {
      if (!this.validateGrant()) {
        return;
      }
      this.loading.grantClient = true;
      const data = {
        client_id: this.grant.client_id,
        access: this.grant.access,
        iceberg: this.grant.iceberg,
      };
      if (this.kmsEnabled && this.grant.encryption !== "default") {
        data.encryption = this.grant.encryption;
      }
      if (this.grant.bucket) {
        data.bucket = this.grant.bucket;
      }
      try {
        this.grantResult = await this.runModuleTask("grant-client", data);
        this.listClients();
        this.listBuckets();
      } catch (e) {
        if (e.validationErrors) {
          for (const v of e.validationErrors) {
            this.error[v.parameter] = "buckets." + v.error;
          }
        } else {
          this.error.grantClient = e.message;
        }
      }
      this.loading.grantClient = false;
    },
    showRevokeModal(client) {
      this.error.revokeClient = "";
      this.revokeTarget = client;
    },
    async revokeClient() {
      this.loading.revokeClient = true;
      this.error.revokeClient = "";
      try {
        await this.runModuleTask(
          "revoke-client",
          { client_id: this.revokeTarget.client_id },
          { hidden: false }
        );
        this.revokeTarget = null;
        this.listClients();
        this.listBuckets();
      } catch (e) {
        this.error.revokeClient = e.message || this.$t("error.generic_error");
      }
      this.loading.revokeClient = false;
    },
  },
};
</script>

<style scoped lang="scss">
@import "../styles/carbon-utils";

.break-word {
  word-wrap: break-word;
  max-width: 30vw;
}
</style>
