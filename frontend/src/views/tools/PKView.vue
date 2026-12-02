<template>
  <!-- 蛋白激酶（PK）页面：直接复用转录因子（TF）页面，仅切换家族类别筛选 -->
  <TFView
    family-class="kinase"
    family-category="PK"
    :show-tree="false"
    title-key="protein_kinases"
  />
</template>

<script setup>
import TFView from '@/views/tools/TFView.vue'
</script>
