//
// Copyright (C) 2026 Genius Dynamics
// SPDX-License-Identifier: GPL-3.0-or-later
//
import to from "await-to-js";

// Run a module task and resolve with its output. Rejects with
// { validationErrors } on validation failure, or with { message } when the
// task cannot be created or is aborted. The component must use the
// TaskService and UtilService mixins.
export default {
  methods: {
    runModuleTask(action, data = {}, { title = "", hidden = true } = {}) {
      return new Promise((resolve, reject) => {
        const eventId = this.getUuid();
        const root = this.core.$root;
        const cleanup = () => {
          root.$off(`${action}-completed-${eventId}`);
          root.$off(`${action}-aborted-${eventId}`);
          root.$off(`${action}-validation-failed-${eventId}`);
        };
        root.$once(
          `${action}-completed-${eventId}`,
          (taskContext, taskResult) => {
            cleanup();
            resolve(taskResult.output);
          }
        );
        root.$once(
          `${action}-aborted-${eventId}`,
          (taskResult, taskContext) => {
            cleanup();
            console.error(`${taskContext.action} aborted`, taskResult);
            reject({ message: this.$t("error.generic_error") });
          }
        );
        root.$once(
          `${action}-validation-failed-${eventId}`,
          (validationErrors) => {
            cleanup();
            reject({ validationErrors });
          }
        );
        to(
          this.createModuleTaskForApp(this.instanceName, {
            action,
            data,
            extra: {
              title: title || this.$t("action." + action),
              isNotificationHidden: hidden,
              eventId,
            },
          })
        ).then(([err]) => {
          if (err) {
            cleanup();
            console.error(`error creating task ${action}`, err);
            reject({ message: this.getErrorMessage(err) });
          }
        });
      });
    },
  },
};
