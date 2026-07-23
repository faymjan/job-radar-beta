<template>
  <div class="table-skeleton" aria-label="正在加载岗位表格">
    <div class="head"><i v-for="n in 7" :key="n" /></div>
    <div v-for="row in 7" :key="row" class="row">
      <i v-for="cell in 7" :key="cell" />
    </div>
  </div>
  <div class="card-skeleton" aria-label="正在加载岗位">
    <div v-for="n in 4" :key="n" class="card"><i/><i/><i/><i/></div>
  </div>
</template>

<style scoped>
.table-skeleton { overflow: hidden; border: 1px solid var(--border); border-radius: 10px; background: var(--surface); }
.head, .row { display: grid; grid-template-columns: 25fr 9fr 13fr 13fr 12fr 11fr 17fr; gap: 14px; padding: 14px; border-bottom: 1px solid var(--border); }
.head { height: 82px; align-items: end; background: var(--surface-subtle); border-bottom: 2px solid var(--primary); }
.row { height: 92px; align-items: center; }
i { display: block; height: 12px; border-radius: 6px; background: linear-gradient(90deg,var(--surface-subtle),var(--border),var(--surface-subtle)); background-size: 200% 100%; animation: pulse 1.3s infinite; }
.head i { height: 38px; }
.card-skeleton { display: none; }
@keyframes pulse { to { background-position: -200% 0; } }
@media (max-width: 768px) {
  .table-skeleton { display: none; }
  .card-skeleton { display: grid; gap: 10px; }
  .card { height: 270px; padding: 18px; border: 1px solid var(--border); border-radius: 9px; background: var(--surface); }
  .card i { width: 70%; margin-bottom: 18px; }
  .card i:nth-child(2) { width: 45%; }.card i:nth-child(3) { width: 85%; }.card i:nth-child(4) { width: 55%; }
}
</style>
