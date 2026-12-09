<script setup lang="ts">
import AppButton from "./AppButton.vue";

// The choices are model text: rendered as plain text, never as HTML.
defineProps<{ choices: string[]; disabled: boolean }>();
defineEmits<{ choose: [choice: string] }>();
</script>

<template>
  <div
    class="choices"
    role="group"
    aria-label="Answer choices"
  >
    <AppButton
      v-for="(choice, index) in choices"
      :key="index"
      size="sm"
      :disabled="disabled"
      @click="$emit('choose', choice)"
    >
      {{ choice }}
    </AppButton>
  </div>
</template>

<style scoped>
.choices { display: flex; flex-wrap: wrap; gap: 6px; }
</style>
