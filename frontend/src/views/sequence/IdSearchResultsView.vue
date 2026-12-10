<template>
  <div class="container mt-4">
    <!-- 加载状态 -->
    <div v-if="isLoading" class="mb-4">
      <el-skeleton :rows="10" animated />
    </div>
    
    <!-- 错误状态 -->
    <el-alert
      v-else-if="errorMessage"
      type="error"
      :title="errorMessage"
      show-icon
      class="mb-4"
    />
    
    <!-- 结果展示 -->
    <div v-else-if="result" class="result-container">
      <!-- 顶部区域：基因信息 + 功能注释交集 -->
      <el-row :gutter="20" class="mb-6">
        <!-- 左上：基因信息 -->
        <el-col :span="10">
          <gene-info-card
            :gene-data="result"
            :title="t('gene_basic_information')"
            :extraAnnotations="annotations"
            class="h-full"
          />
        </el-col>
        
        <!-- 右上：蛋白3D结构 -->
        <el-col :span="14">
          <el-card class="h-full">
            <template #header>
              <div class="card-header-flex">
                <h3 class="card-title">Protein Structure</h3>
                <el-select
                  v-if="pdbHits.length > 0"
                  v-model="selectedPdbIndex"
                  size="small"
                  style="width: 200px"
                  @change="onPdbSelectChange"
                >
                  <el-option
                    v-for="(hit, index) in pdbHits"
                    :key="index"
                    :label="`${hit.pdb_id} (Identity: ${(hit.identity * 100).toFixed(1)}%)`"
                    :value="index"
                  />
                </el-select>
              </div>
            </template>
            <div class="structure-content">
              <div v-if="pdbLoading" class="pdb-loading">
                <el-skeleton :rows="8" animated />
              </div>
              <div v-else-if="pdbError">
                <el-alert :title="pdbError" type="warning" :closable="false" show-icon />
              </div>
              <div v-else-if="selectedPdbId">
                <ProteinStructureViewer
                  :pdb-id="selectedPdbId"
                  :entity-target="selectedHit?.raw_target"
                  :chain="selectedHit?.chain"
                  :hit-info="selectedHit"
                />
              </div>
              <div v-else class="empty-state">
                <el-empty description="No protein structure available" />
              </div>
            </div>
          </el-card>
        </el-col>
      </el-row>

      <!-- 下方区域：功能模块导航 -->
      <el-card class="mb-4">
        <template #header>
          <div class="nav-tabs-container">
            <el-tabs 
              v-model="activeTab" 
              type="card"
              class="nav-tabs"
            >
              <el-tab-pane label="JBrowse" name="jbrowse" v-if="jbrowse_url">
                <template #label>
                  <span class="tab-icon">
                    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <rect x="3" y="3" width="18" height="18" rx="2" />
                      <line x1="9" y1="9" x2="15" y2="9" />
                      <line x1="9" y1="15" x2="15" y2="15" />
                    </svg>
                  </span>
                  JBrowse
                </template>
              </el-tab-pane>
              <el-tab-pane label="GFF" name="gff" v-if="hasGffData">
                <template #label>
                  <span class="tab-icon">
                    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2z" />
                      <polyline points="14 2 14 8 20 8" />
                      <line x1="16" y1="13" x2="8" y2="13" />
                      <line x1="16" y1="17" x2="8" y2="17" />
                      <polyline points="10 9 9 9 8 9" />
                    </svg>
                  </span>
                  GFF
                </template>
              </el-tab-pane>
              <el-tab-pane label="Expression" name="expression" v-if="expressionData.length > 0">
                <template #label>
                  <span class="tab-icon">
                    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <path d="M18 20V10" />
                      <path d="M12 20V4" />
                      <path d="M6 20v-6" />
                    </svg>
                  </span>
                  Expression
                </template>
              </el-tab-pane>
              <el-tab-pane label="Sequence" name="sequence">
                <template #label>
                  <span class="tab-icon">
                    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <polyline points="4 7 4 4 20 4 20 7" />
                      <line x1="9" y1="20" x2="15" y2="20" />
                      <line x1="12" y1="4" x2="12" y2="20" />
                    </svg>
                  </span>
                  Sequence
                </template>
              </el-tab-pane>
              <el-tab-pane label="Synteny" name="synteny">
                <template #label>
                  <span class="tab-icon">
                    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <path d="M2 12h20" />
                      <path d="M6 8v8" />
                      <path d="M18 8v8" />
                      <circle cx="12" cy="12" r="2" />
                    </svg>
                  </span>
                  Synteny
                </template>
              </el-tab-pane>
              <el-tab-pane label="Orthogroup / HOG" name="orthogroup">
                <template #label>
                  <span class="tab-icon">
                    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <circle cx="6" cy="6" r="3" />
                      <circle cx="18" cy="6" r="3" />
                      <circle cx="12" cy="18" r="3" />
                      <line x1="8.5" y1="7.5" x2="10.5" y2="16" />
                      <line x1="15.5" y1="7.5" x2="13.5" y2="16" />
                    </svg>
                  </span>
                  Orthogroup / HOG
                </template>
              </el-tab-pane>
              <el-tab-pane label="GO annotation" name="goAnnotation" v-if="goAnnotationData.length > 0">
                  <template #label>
                  <span class="tab-icon">
                    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2z" />
                      <polyline points="14 2 14 8 20 8" />
                      <line x1="16" y1="13" x2="8" y2="13" />
                      <line x1="16" y1="17" x2="8" y2="17" />
                      <polyline points="10 9 9 9 8 9" />
                    </svg>
                  </span>
                  GO annotation
                </template>
              </el-tab-pane>
              <el-tab-pane label="KEGG annotation" name="keggAnnotation" v-if="keggAnnotationData.length > 0">
                  <template #label>
                  <span class="tab-icon">
                    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2z" />
                      <polyline points="14 2 14 8 20 8" />
                      <line x1="16" y1="13" x2="8" y2="13" />
                      <line x1="16" y1="17" x2="8" y2="17" />
                      <polyline points="10 9 9 9 8 9" />
                    </svg>
                  </span>
                  KEGG annotation
                </template>
              </el-tab-pane>
              <el-tab-pane label="Annotations" name="annotations" v-if="otherAnnotationRows.length > 0">
                <template #label>
                  <span class="tab-icon">
                    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <path d="M7 21h10" />
                      <path d="M17 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V5a2 2 0 0 0-2-2z" />
                      <path d="M9 7h6" />
                      <path d="M9 11h6" />
                      <path d="M9 15h6" />
                    </svg>
                  </span>
                  Annotations
                </template>
              </el-tab-pane>
            </el-tabs>
          </div>
        </template>
        
        <!-- JBrowse 内容 -->
        <div v-if="activeTab === 'jbrowse'" class="tab-content">
          <div class="jbrowse-container">
            <iframe :src="jbrowse_url" class="jbrowse-iframe"></iframe>
          </div>
        </div>
        
        <!-- GFF 内容 -->
        <div v-if="activeTab === 'gff'" class="tab-content">
          <div class="d-flex justify-content-between align-items-center mb-3">
            <span class="table-info">
              Showing {{ (currentPage - 1) * pageSize + 1 }} to {{ Math.min(currentPage * pageSize, gffData.length) }} of {{ gffData.length }} entries
            </span>
            <div>
              <el-button type="success" size="small" @click="downloadGff('txt')">Download as TXT</el-button>
              <el-button type="success" size="small" class="ml-2" @click="downloadGff('gff')">Download as GFF</el-button>
            </div>
          </div>
          <el-table
            :data="currentPageGffData"
            style="width: 100%"
            stripe
            border
            :default-sort="{ prop: 'start', order: 'ascending' }"
          >
            <el-table-column prop="seqid" label="Seqid" min-width="100" />
            <el-table-column prop="source" label="Source" min-width="100" />
            <el-table-column prop="type" label="Type" min-width="100" />
            <el-table-column prop="start" label="Start" min-width="100" />
            <el-table-column prop="end" label="End" min-width="100" />
            <el-table-column label="Score" min-width="50">
              <template #default="scope">
                {{ scope.row.value || scope.row.score || '-' }}
              </template>
            </el-table-column>
            <el-table-column prop="strand" label="Strand" min-width="50" />
            <el-table-column prop="phase" label="Phase" min-width="50" />
            <el-table-column prop="attributes" label="Attributes" min-width="200" />
            <!-- 下载本 feature 的基因组序列（按坐标，调用后端 region_sequence，文件名为基因_类型——起始终止位置） -->
            <el-table-column label="Download sequence" min-width="130" width="180">
              <template #default="scope">
                <el-button
                  size="small"
                  type="primary"
                  plain
                  :disabled="!scope.row.genome || !scope.row.seqid || scope.row.start === undefined || scope.row.end === undefined"
                  @click="downloadFeatureSequence(scope.row)"
                >
                  {{ t('gff_download_sequence') }}
                </el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-pagination
            v-model:current-page="currentPage"
            v-model:page-size="pageSize"
            :page-sizes="[10, 20, 50, 100]"
            layout="total, sizes, prev, pager, next, jumper"
            :total="currentTranscriptGffData.length"
            class="mt-3"
          />
        </div>
        
        <!-- Expression 内容 -->
        <div v-if="activeTab === 'expression'" class="tab-content">
          <div class="d-flex justify-content-between align-items-center mb-3">
            <span class="table-info">Gene Expression Data</span>
            <el-button type="success" size="small" @click="downloadExpressionData">
              {{ t('download_data') }}
            </el-button>
          </div>
          <el-table
            :data="expressionData"
            style="width: 100%"
            stripe
            border
          >
            <el-table-column label="Gene ID" width="180">
              <template #default="scope">
                <router-link :to="{
                  path: '/tools/gene-expression-efp/',
                  query: {
                    gene_id: scope.row.geneid,
                    genome_id: result?.genome_id
                  }
                }">
                  {{ scope.row.geneid }}
                </router-link>
              </template>
            </el-table-column>
            <el-table-column 
              v-for="tissue in expressionTissues" 
              :key="tissue"
              :prop="tissue" 
              :label="tissue"
              min-width="100"
            >
              <template #default="scope">
                <div v-if="scope.row[tissue] !== undefined">
                  {{ scope.row[tissue].toFixed(4) }}
                </div>
                <div v-else>-</div>
              </template>
            </el-table-column>
          </el-table>
        </div>
        
        <!-- Sequence 内容 -->
        <div v-if="activeTab === 'sequence'" class="tab-content">
          <!-- 转录本选择器 -->
          <div v-if="hasMultipleTranscripts" class="mb-4">
            <h4 class="h6 mb-2">{{ t('transcript_selector') }}</h4>
            <el-select v-model="selectedTranscriptIndex" @change="switchTranscript" class="w-auto" style="min-width: 400px;">
              <el-option
                v-for="(transcript, index) in result.mrna_transcripts"
                :key="index"
                :label="`${transcript.id} (Protein Length: ${transcript.protein_seq && transcript.protein_seq !== 'N/A' && transcript.protein_seq !== 'unavailable' && transcript.protein_seq !== 'Protein sequence not found' ? transcript.protein_seq.length : 'N/A'} aa)`"
                :value="index"
              />
            </el-select>
          </div>
          
          <!-- 使用通用序列展示组件 -->
          <sequence-display
            display-mode="buttons"
            :gene_seq="result.gene_seq"
            :mrna_seq="result.mrna_seq"
            :upstream_seq="result.upstream_seq"
            :downstream_seq="result.downstream_seq"
            :cdna_seq="result.cdna_seq"
            :cds_seq="result.cds_seq"
            :protein_seq="result.protein_seq"
            :gene_id="result.IDs"
            :current-transcript="currentTranscript || undefined"
            :loading="isLoading"
            @show-sequence="handleShowSequence"
            @length-change="handleLengthChange"
          />
        
          <div class="mb-3 mt-4">
            <el-button type="success" @click="showDownloadDialog">Download Data</el-button>
            <el-button
              v-if="hasMultipleTranscripts"
              type="primary"
              class="ml-2"
              @click="showCurrentTranscriptDownloadDialog"
            >
              Download Current Transcript Sequences
            </el-button>
          </div>
          
          <!-- 下载参数弹窗 -->
          <el-dialog
            v-model="downloadDialogVisible"
            title="Download Parameters"
            width="500px"
          >
            <el-form :model="downloadForm" label-width="120px">
              <el-form-item label="Data Type">
                <el-checkbox-group v-model="downloadForm.dataTypes">
                  <el-checkbox label="genomic">Genomic</el-checkbox>
                  <el-checkbox label="mrna">mRNA</el-checkbox>
                  <el-checkbox label="upstream">Upstream</el-checkbox>
                  <el-checkbox label="downstream">Downstream</el-checkbox>
                  <el-checkbox label="cdna">cDNA</el-checkbox>
                  <el-checkbox label="cds">CDS</el-checkbox>
                  <el-checkbox label="protein">Protein</el-checkbox>
                </el-checkbox-group>
              </el-form-item>
              <el-form-item label="Format">
                <el-radio-group v-model="downloadForm.format">
                  <el-radio label="fasta">FASTA</el-radio>
                  <el-radio label="txt">TXT</el-radio>
                </el-radio-group>
              </el-form-item>
            </el-form>
            <template #footer>
              <span class="dialog-footer">
                <el-button @click="downloadDialogVisible = false">Cancel</el-button>
                <el-button type="primary" @click="downloadSelectedData">Download</el-button>
              </span>
            </template>
          </el-dialog>
        </div>
        
        <!-- Synteny 内容（微共线性，与注释标签页同一区域） -->
        <div v-if="activeTab === 'synteny'" class="tab-content">
          <div class="synteny-toolbar">
            <el-radio-group v-model="syntenyMode" size="small" @change="onSyntenyModeChange">
              <el-radio-button value="intra">Intra</el-radio-button>
              <el-radio-button value="inter">Inter</el-radio-button>
            </el-radio-group>
            <el-select
              v-if="syntenyMode === 'inter'"
              v-model="syntenyTarget"
              size="small"
              filterable
              placeholder="Target genome"
              class="synteny-target-select"
              @change="loadSynteny"
            >
              <el-option
                v-for="genome in interTargetOptions"
                :key="genome"
                :label="genome"
                :value="genome"
              />
            </el-select>
          </div>
          <div class="synteny-content">
            <el-skeleton v-if="microLoading" :rows="6" animated />
            <el-alert
              v-else-if="microError"
              :title="microError"
              type="info"
              :closable="false"
              show-icon
            />
            <MicroSyntenyChart
              v-else-if="microLayout"
              :layout="microLayout"
              :query-gene-id="queryGeneId"
              :source-id="queryGenomeId"
              :target-id="syntenyMode === 'intra' ? queryGenomeId : syntenyTarget"
              :only-query-default="true"
            />
            <el-empty v-else description="No synteny data" :image-size="80" />
          </div>
        </div>

        <!-- Orthogroup / HOG 内容：按基因筛选，只展示该基因所属的一个 OG -->
        <div v-if="activeTab === 'orthogroup'" class="tab-content">
          <div class="orthogroup-content">
            <el-skeleton v-if="ogLoading" :rows="6" animated />
            <el-alert
              v-else-if="ogError"
              :title="ogError"
              type="info"
              :closable="false"
              show-icon
            />
            <OrthogroupAnalysis
              v-else-if="ogGroup"
              :og-code="ogGroup?.og_code"
              compact
              :summary="ogGroup"
            />
            <el-empty
              v-else-if="!ogLoading && !ogError"
              description="No orthogroup data for this gene."
              :image-size="80"
            />
          </div>
        </div>

        <!-- GO Annotation 内容：按 GO 类别（BP / MF / CC）分三类展示，不再混合在一起 -->
        <div v-if="activeTab === 'goAnnotation'" class="tab-content">
          <div class="annotation-toolbar">
            <span class="annotation-count">{{ goCategoryGroupsTotal.length }} GO terms</span>
            <el-input
              v-model="goFilter"
              size="small"
              clearable
              placeholder="Filter by GO ID, term or description"
              class="annotation-search"
            />
          </div>
          <template v-for="(group, cat) in filteredGoCategoryGroups" :key="cat">
            <div v-if="group.rows.length" class="go-category-section mb-4">
              <h4 class="go-category-title">
                <el-tag
                  :type="goCategoryTagType(cat)"
                  size="small"
                  effect="light"
                  class="go-category-tag"
                >
                  {{ goCategoryTitle(cat) }}
                </el-tag>
                <span class="go-category-count">{{ group.rows.length }} terms</span>
              </h4>
              <el-table
                :data="group.rows"
                border
                stripe
                size="small"
                max-height="480"
              >
                <el-table-column label="Namespace" width="170">
                  <template #default="scope">
                    <el-tag :type="scope.row.tag" size="small" effect="light">
                      {{ scope.row.namespaceLabel }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="GO ID" width="140">
                  <template #default="scope">
                    <a
                      class="annotation-link"
                      :href="`https://www.ebi.ac.uk/QuickGO/term/${scope.row.id}`"
                      target="_blank"
                      rel="noopener noreferrer"
                    >{{ scope.row.id }}</a>
                  </template>
                </el-table-column>
                <el-table-column prop="term" label="Term" min-width="220" show-overflow-tooltip />
                <el-table-column prop="description" label="Description" min-width="340" show-overflow-tooltip />
                <template #empty>
                  <span class="text-muted">No matching GO annotations.</span>
                </template>
              </el-table>
            </div>
          </template>
        </div>

        <!-- KEGG Annotation 内容 -->
        <div v-if="activeTab === 'keggAnnotation'" class="tab-content">
          <div class="annotation-toolbar">
            <span class="annotation-count">{{ keggAnnotationData.length }} KEGG entries</span>
            <el-input
              v-model="keggFilter"
              size="small"
              clearable
              placeholder="Filter by KEGG ID, name or description"
              class="annotation-search"
            />
          </div>
          <el-table
            :data="filteredKeggAnnotationRows"
            border
            stripe
            size="small"
            max-height="600"
          >
            <el-table-column label="KEGG ID" width="140">
              <template #default="scope">
                <a
                  class="annotation-link"
                  :href="`https://www.genome.jp/dbget-bin/www_bget?ko+${scope.row.id}`"
                  target="_blank"
                  rel="noopener noreferrer"
                >{{ scope.row.id }}</a>
              </template>
            </el-table-column>
            <el-table-column prop="name" label="Name" min-width="200" show-overflow-tooltip />
            <el-table-column prop="description" label="Description" min-width="340" show-overflow-tooltip />
            <el-table-column label="EC" width="120">
              <template #default="scope">{{ scope.row.ec || '-' }}</template>
            </el-table-column>
            <template #empty>
              <span class="text-muted">No matching KEGG annotations.</span>
            </template>
          </el-table>
        </div>

        <!-- Annotations 内容：合并为统一表格，避免多张表堆叠错位 -->
        <div v-if="activeTab === 'annotations'" class="tab-content">
          <div class="annotation-toolbar">
            <span class="annotation-count">{{ displayAnnotationRows.length }} annotations</span>
            <!-- 统一来源筛选（eggNOG / InterProScan / UniProt / 现有其他来源） -->
            <el-select
              v-model="sourceFilter"
              size="small"
              clearable
              class="annotation-filter"
              style="width: 160px"
            >
              <el-option
                v-for="opt in sourceFilterOptions"
                :key="opt.value"
                :label="opt.label"
                :value="opt.value"
              />
            </el-select>
            <!-- InterProScan 按 Analysis 具体库名筛选（不同 DB 语义分开展示，保留同蛋白全部匹配） -->
            <el-select
              v-if="analysisFilterOptions.length"
              v-model="analysisFilter"
              size="small"
              clearable
              class="annotation-filter"
              style="width: 220px"
            >
              <el-option
                v-for="opt in analysisFilterOptions"
                :key="opt.value"
                :label="opt.label"
                :value="opt.value"
              />
            </el-select>
            <el-input
              v-model="otherFilter"
              size="small"
              clearable
              placeholder="Filter by source, ID or annotation"
              class="annotation-search"
            />
          </div>
          <el-table
            :data="displayAnnotationRows"
            border
            stripe
            size="small"
            max-height="600"
            row-key="annotation_id"
          >
            <!-- 行展开：点击行查看详情（15 列 + XML 补充 + 结构示意图） -->
            <el-table-column label="Source" width="170">
              <template #default="scope">
                <el-tag size="small" effect="light" :type="annotationTagType(scope.row.sourceType)">
                  {{ getAnnotationLabel(scope.row.sourceType) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="Annotation ID" width="200">
              <template #default="scope">
                <a
                  v-if="scope.row.annotation_id && getAnnotationUrl(scope.row.analysis || scope.row.sourceType, scope.row.annotation_id)"
                  class="annotation-link"
                  :href="getAnnotationUrl(scope.row.analysis || scope.row.sourceType, scope.row.annotation_id) || undefined"
                  target="_blank"
                  rel="noopener noreferrer"
                >{{ scope.row.annotation_id }}</a>
                <span v-else>{{ scope.row.annotation_id || '-' }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="annotation" label="Annotation" min-width="420" show-overflow-tooltip>
              <template #default="scope">
                <template v-if="dictText(scope.row)">
                  <!-- 字典 name/description 优先展示；与原始 annotation 重复时抑制展示，避免重复 -->
                  <span v-if="scope.row.dict_name" class="dict-name">{{ scope.row.dict_name }}</span>
                  <template v-if="scope.row.dict_description && scope.row.dict_description !== scope.row.dict_name">
                    <span class="dict-desc">{{ scope.row.dict_description }}</span>
                  </template>
                  <template v-if="rawAnnotation(scope.row) && !isDuplicate(scope.row)">
                    <span class="dict-raw">{{ scope.row.annotation }}</span>
                  </template>
                </template>
                <span v-else>{{ scope.row.annotation || '-' }}</span>
              </template>
            </el-table-column>
            <!-- InterProScan 结构示意图（按来源分色区间，真实 Start/Stop）；仅在 InterProScan 行且有坐标时渲染 -->
            <el-table-column label="Structure" min-width="340">
              <template #default="scope">
                <div
                  v-if="scope.row.sourceType === 'InterProScan' && scope.row.structureData && scope.row.structureData.length"
                  class="interprostructure"
                  :style="{ width: '100%' }"
                >
                  <div class="interprostructure-track-label">Protein structure diagram (real Start–Stop)</div>
                  <svg
                    class="interprostructure-svg"
                    :style="{ width: '100%', height: '120px', display: 'block' }"
                    preserveAspectRatio="none"
                  >
                    <!-- 坐标轴：按序列长度映射到 SVG 宽度 -->
                    <line
                      x1="0" y1="64" x2="600" y2="64"
                      stroke="#e9ecef"
                      stroke-width="1"
                    />
                    <line
                      x1="0" y1="64" x2="0" y2="56"
                      stroke="#9aa5b1"
                      stroke-width="1"
                    />
                    <line
                      x1="0" y1="64" x2="600" y2="72"
                      stroke="#9aa5b1"
                      stroke-width="1"
                    />
                    <line
                      x1="600" y1="64" x2="600" y2="56"
                      stroke="#9aa5b1"
                      stroke-width="1"
                    />
                    <text x="600" y="86" text-anchor="end" font-size="10" fill="#6c757d">Stop</text>
                    <text x="0" y="86" font-size="10" fill="#6c757d">Start</text>
                    <g v-for="(item, idx) in scope.row.structureData" :key="idx">
                      <rect
                        :x="(item.start ?? 0) / Math.max(scope.row.sequence_length || 1, 1) * 600"
                        :y="50"
                        :width="Math.max((item.stop ?? item.start ?? 0) - (item.start ?? 0), 1) / Math.max(scope.row.sequence_length || 1, 1) * 600"
                        :height="14"
                        :fill="interproScanDbColor(item.db)"
                        rx="2"
                      />
                      <title>{{ item.signature || item.db }}</title>
                    </g>
                  </svg>
                  <div class="interprostructure-legend">
                    <span v-for="(item, idx) in scope.row.structureData" :key="idx" class="interprostructure-legend-item">
                      <span class="legend-dot" :style="{ background: interproScanDbColor(item.db) }"></span>
                      {{ item.db }}
                    </span>
                  </div>
                </div>
                <span v-else-if="scope.row.sourceType === 'InterProScan'" class="text-muted">{{ t('interproscan_no_coordinate') }}</span>
              </template>
            </el-table-column>
            <el-table-column label="Detail" min-width="90">
              <template #default="scope">
                <el-button
                  size="small"
                  type="primary"
                  plain
                  @click="expandInterproscanDetail(scope.row)"
                >
                  {{ t('interproscan_detail_action') }}
                </el-button>
              </template>
            </el-table-column>
            <template #empty>
              <span class="text-muted">No matching annotations.</span>
            </template>
          </el-table>
        </div>
      </el-card>
    </div>

    <!-- InterProScan / 注释详情展开对话框（只读展示该行全部字段，不改动分析流程） -->
    <el-dialog
      v-model="interproscanDetailVisible"
      :title="t('interproscan_detail_title')"
      width="640px"
      append-to-body
    >
      <div v-if="interproscanDetailSelected" class="interproscan-detail-body">
        <div class="interproscan-detail-row">
          <span class="interproscan-detail-label">Source</span>
          <span>{{ interproscanDetailSelected.analysis || interproscanDetailSelected.sourceType || '-' }}</span>
        </div>
        <div class="interproscan-detail-row">
          <span class="interproscan-detail-label">Annotation ID</span>
          <span>{{ interproscanDetailSelected.annotation_id || '-' }}</span>
        </div>
        <div class="interproscan-detail-row">
          <span class="interproscan-detail-label">Annotation</span>
          <span>{{ interproscanDetailSelected.annotation || dictText(interproscanDetailSelected) || '-' }}</span>
        </div>
        <div v-if="interproscanDetailSelected.interpro_accession" class="interproscan-detail-row">
          <span class="interproscan-detail-label">InterPro ID</span>
          <span>{{ interproscanDetailSelected.interpro_accession }}</span>
        </div>
        <div v-if="interproscanDetailSelected.interpro_desc" class="interproscan-detail-row">
          <span class="interproscan-detail-label">InterPro desc</span>
          <span>{{ interproscanDetailSelected.interpro_desc }}</span>
        </div>
        <div v-if="interproscanDetailSelected.query" class="interproscan-detail-row">
          <span class="interproscan-detail-label">eggNOG query</span>
          <span>{{ interproscanDetailSelected.query }}</span>
        </div>
        <div v-if="interproscanDetailSelected.evalue != null" class="interproscan-detail-row">
          <span class="interproscan-detail-label">E-value</span>
          <span>{{ interproscanDetailSelected.evalue }}</span>
        </div>
        <div v-if="interproscanDetailSelected.score != null" class="interproscan-detail-row">
          <span class="interproscan-detail-label">Score</span>
          <span>{{ interproscanDetailSelected.score }}</span>
        </div>
        <div v-if="interproscanDetailSelected.start != null" class="interproscan-detail-row">
          <span class="interproscan-detail-label">Start–Stop</span>
          <span>{{ interproscanDetailSelected.start }}–{{ interproscanDetailSelected.stop }}</span>
        </div>
        <div v-if="interproscanDetailSelected.extra" class="interproscan-detail-row">
          <span class="interproscan-detail-label">Raw extra</span>
          <span class="interproscan-detail-mono">{{ JSON.stringify(interproscanDetailSelected.extra) }}</span>
        </div>
      </div>
      <template #footer>
        <el-button size="default" @click="interproscanDetailVisible = false">{{ t('close') }}</el-button>
      </template>
    </el-dialog>
    
    <!-- 序列弹窗组件 -->
    <sequence-modal
      v-model:show-modal="showModal"
      :modal-title="modalTitle"
      :modal-content="modalContent"
      :current-seq-type="currentSeqType"
      :current-gene-id="currentGeneId"
    />
    
    <!-- 回到顶部 -->
    <el-backtop :right="40" :bottom="40" />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, reactive, onMounted, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import httpInstance from '@/utils/http.js'
import SequenceDisplay from '@/components/data-display/SequenceDisplay.vue'
import SequenceModal from '@/components/data-display/SequenceModal.vue'
import GeneInfoCard from '@/components/data-display/GeneInfoCard.vue'
import ProteinStructureViewer from '@/components/data-display/ProteinStructureViewer.vue'
import MicroSyntenyChart from '@/components/genome/MicroSyntenyChart.vue'
import OrthogroupAnalysis from '@/components/data-display/OrthogroupAnalysis.vue'
import { buildMicroLayout } from '@/components/genome/microSynteny'
import {
  getMicrosynteny,
  getDictionaryEntries,
  mapDictionarySource,
  getSyntenyPairs,
  getOrthologByGene,
  resolveOrthoGeneId,
  getGeneInterproscanMatches,
  type MicrosyntenyResult,
  type OrthologOrthogroup,
  type DictionaryEntry,
} from '@/api/index'
import { v4 as uuidv4 } from 'uuid'
import { ElMessage } from 'element-plus'
import { useGeneSearchStore } from '@/stores/modules/geneSearch'
import { useNavigationStore } from '@/stores/modules/navigation'

const { t } = useI18n()

// 定义类型
interface Annotation {
  annotation: string
  annotation_id?: string
  annotation_source?: string
  geneid_id?: string
  genome_id?: string
  id_id?: string
  id?: string
  type?: string
  go_id?: string
  go_type?: string
  go_description?: string
  kegg_id?: string
  kegg_type?: string
  kegg_description?: string
  /** 注释字典（SQLite 索引）补全的名称/描述 */
  dict_name?: string
  dict_description?: string
  /** 来源类型（统一表格分类：eggNOG / InterProScan / UniProt / 其他） */
  sourceType?: string
  /** InterProScan：Analysis 具体库名 */
  analysis?: string
  /** InterProScan：Analysis 展示分类 */
  analysisClass?: string
  /** InterProScan：InterPro accession（ipr_id） */
  interpro_accession?: string
  /** InterProScan：InterPro 描述（ipr_desc） */
  interpro_desc?: string
  /** InterProScan 级别（L1=IPR / L2=域家族 / L3=结构分类），来自 source.level */
  interpro_level?: string
  /** InterProScan：真实起始/终止坐标 */
  start?: number | string
  stop?: number | string
  sequence_length?: string
  /** InterProScan：结构示意图数据（区间 + 库名） */
  structureData?: InterProscanStructureData[]
  /** InterProScan：TSV 原始匹配行（XML 补充数据源） */
  extra?: Record<string, any>
  // eggNOG 21 列（任务三：eggNOG 统一展示字段，多值字段已拆分）
  query?: string
  seed_ortholog?: string
  evalue?: number | string
  score?: number | string
  eggNOG_OGs?: string
  max_annot_lvl?: string
  COG_category?: string
  Description?: string
  Preferred_name?: string
  GOs?: string[]
  EC?: string[]
  KEGG_ko?: string[]
  KEGG_Pathway?: string[]
  KEGG_Module?: string[]
  KEGG_Reaction?: string[]
  KEGG_rclass?: string[]
  BRITE?: string[]
  KEGG_TC?: string[]
  CAZy?: string[]
  BiGG_Reaction?: string[]
  PFAMs?: string[]
}

/** InterProScan 结构示意图数据项（按真实坐标区间，按来源分色） */
interface InterProscanStructureData {
  db: string
  signature?: string
  signature_desc?: string
  interpro_accession?: string
  interpro_desc?: string
  start?: number
  stop?: number
  length?: number
}

interface GffItem {
  seqid?: string
  source?: string
  type?: string
  start?: number | string
  end?: number | string
  score?: string
  value?: string
  strand?: string
  phase?: string
  attributes?: string
  /** 基因 ID（geneid，含版本后缀；用于文件名取"基因"部分，缺省用 seqid） */
  geneid?: string
  /** 基因组名（region_sequence API 需要） */
  genome?: string
}

interface Result {
  IDs: string
  geneid?: string
  id?: string
  seqid?: string
  start?: number | string
  end?: number | string
  strand?: string
  gene_seq?: string
  mrna_seq?: string
  mrna_transcripts?: any[]
  upstream_seq?: string
  downstream_seq?: string
  cdna_seq?: string
  cds_seq?: string
  protein_seq?: string
  genome_id?: string
  gene_go_result?: any[]
  gene_kegg_result?: any[]
  geneid_result?: any[]
  jbrowse_url?: string
  gff_data?: GffItem[]
}

// 获取store
const geneSearchStore = useGeneSearchStore()
const navigationStore = useNavigationStore()

// 状态管理
const result = ref<Result | null>(null)
const hasFetched = ref(false)
const annotations = ref<Record<string, Annotation[]>>({})
// 基因级 InterProScan / eggNOG 统一展示状态（只读查询，按 gene_id 缓存，不同基因关联独立）
const geneInterproscanCache = ref<Record<string, any>>({})
const geneInterproscanFailed = ref<Record<string, string>>({})
const interproscanDetailRows = ref<any[]>([])
const interproscanStructureData = ref<InterProscanStructureData[]>([])
const selectedDetailRowKey = ref('')
const analysisFilter = ref('')

const jbrowse_url = ref('')
const isLoading = ref(false)
const errorMessage = ref('')

// 当前激活的标签页
const activeTab = ref('sequence')

// ==================== 共线性（intra / inter） ====================
const queryGeneId = computed(() => result.value?.IDs || result.value?.geneid || '')
const queryGenomeId = computed(() => result.value?.genome_id || '')

const syntenyPairs = ref<{ source: string; target: string }[]>([])
const syntenyMode = ref<'intra' | 'inter'>('intra')
const syntenyTarget = ref('')
const microData = ref<MicrosyntenyResult | null>(null)
const microLoading = ref(false)
const microError = ref('')

const microLayout = computed(() =>
  microData.value && queryGeneId.value
    ? buildMicroLayout(microData.value, queryGeneId.value)
    : null,
)

/** 与当前基因所在基因组有预计算共线性的其他基因组（inter 模式可选目标） */
const interTargetOptions = computed(() => {
  const g = queryGenomeId.value
  const set = new Set<string>()
  for (const p of syntenyPairs.value) {
    if (p.source === g && p.target !== g) set.add(p.target)
    if (p.target === g && p.source !== g) set.add(p.source)
  }
  return [...set].sort()
})

/** 当前基因组是否具备自身共线性（intra 模式可用） */
const hasIntraPair = computed(() =>
  syntenyPairs.value.some((p) => p.source === queryGenomeId.value && p.target === queryGenomeId.value),
)

async function loadSyntenyPairs() {
  const res = await getSyntenyPairs()
  if (res.code === 0 && Array.isArray(res.data?.pairs)) {
    syntenyPairs.value = res.data.pairs
  }
}

async function loadSynteny() {
  const gene = queryGeneId.value
  const genome = queryGenomeId.value
  microData.value = null
  microError.value = ''
  if (!gene || !genome) return

  const target = syntenyMode.value === 'intra' ? genome : syntenyTarget.value || interTargetOptions.value[0] || ''
  if (!target) {
    microError.value = 'No inter-genome synteny set is available for this genome.'
    return
  }
  microLoading.value = true
  try {
    const res = await getMicrosynteny({ source: genome, target, gene_ids: gene })
    if (res.code !== 0) {
      microError.value = res.message || 'No precomputed synteny for this pair.'
      return
    }
    microData.value = res.data
    if (!microLayout.value) {
      microError.value = 'This gene is not located in any syntenic block.'
    }
  } catch (e: any) {
    microError.value = e?.message || 'Failed to load synteny data.'
  } finally {
    microLoading.value = false
  }
}

function onSyntenyModeChange() {
  if (syntenyMode.value === 'inter' && !syntenyTarget.value) {
    syntenyTarget.value = interTargetOptions.value[0] || ''
  }
  loadSynteny()
}

// ==================== 同源 OG / HOG ====================
const ogGroups = ref<OrthologOrthogroup[]>([])
const ogLoading = ref(false)
const ogError = ref('')
const activeOgCode = ref('')

/**
 * 按基因筛选：一个基因只属于一个 OG，只展示它所属的那一个 OG。
 * 以成员基因列表（OrthoFinder 蛋白 ID 与 genemaster geneid）匹配查询基因，
 * 匹配不到时回退展示第一个 OG（数据形状不匹配时的降级，保证页面仍有内容）。
 */
function geneInOgMembers(og: OrthologOrthogroup, gene: string): boolean {
  const geneLower = gene.trim().toLowerCase()
  if (!geneLower) return false
  const members = og.species_members ?? []
  const genes = members
    .flatMap((member) => member.genes ?? [])
    .map((member) =>
      [member.ortho_gene, member.genemaster_geneid].filter(Boolean).map((v) => String(v).toLowerCase()),
    )
    .flat()
  return genes.includes(geneLower)
}

const ogGroup = computed<OrthologOrthogroup | null>(() => {
  const gene = queryGeneId.value
  if (gene) {
    // 一个基因只属于一个 OG：遍历候选 OG，取第一个包含该基因的（匹配成员基因列表）
    for (const og of ogGroups.value) {
      if (geneInOgMembers(og, gene)) return og
    }
    return null
  }
  return ogGroups.value[0] ?? null
})

async function loadOrthogroups() {
  const gene = queryGeneId.value
  ogGroups.value = []
  ogError.value = ''
  if (!gene) return
  ogLoading.value = true
  try {
    // OrthoFinder 只认带转录本后缀的蛋白 ID，未命中时自动补 `.1` 再试
    const resolved = await resolveOrthoGeneId(gene)
    const res = await getOrthologByGene(resolved)
    if (res.found && res.orthogroups.length) {
      ogGroups.value = res.orthogroups
      activeOgCode.value = res.orthogroups[0]?.og_code || ''
    } else {
      ogError.value = 'No orthogroup found for this gene.'
    }
  } catch (e: any) {
    ogError.value = e?.message || 'Failed to load orthogroup data.'
  } finally {
    ogLoading.value = false
  }
}

/** 基因数据就绪后加载共线性与同源模块 */
async function initGeneModules() {
  if (!result.value) return
  if (!syntenyPairs.value.length) await loadSyntenyPairs()
  if (syntenyMode.value === 'inter' && !syntenyTarget.value) {
    syntenyTarget.value = interTargetOptions.value[0] || ''
  }
  await Promise.all([loadSynteny(), loadOrthogroups()])
}

watch(result, (val) => {
  if (val) initGeneModules()
})

// 计算是否有序列信息
const has_sequences = computed(() => {
  if (!result.value) return false
  const hasDirectSequences = !!(result.value.gene_seq || result.value.mrna_seq || result.value.upstream_seq || result.value.downstream_seq || result.value.cdna_seq || result.value.cds_seq || result.value.protein_seq)
  const hasTranscriptSequences = !!(result.value.mrna_transcripts && result.value.mrna_transcripts.length > 0)
  const hasGeneId = !!(result.value.IDs)
  return hasDirectSequences || hasTranscriptSequences || hasGeneId
})

// 转录本选择相关
const selectedTranscriptIndex = ref(0)

// GFF数据相关
const gffData = ref<GffItem[]>([])
const hasGffData = ref(false)

// PDB 蛋白结构搜索相关
interface PdbHit {
  rank: number
  pdb_id: string
  /** RCSB 原始 target 名（pdb_id_实体编号），用于映射实体编号 -> PDB 文件真实链 */
  raw_target?: string
  chain: string
  evalue: number
  bitscore: number
  identity: number
  description: string
  cov_q: number
  cov_t: number
}
const pdbHits = ref<PdbHit[]>([])
const selectedPdbIndex = ref(0)
const pdbLoading = ref(false)
const pdbError = ref('')

const selectedPdbId = computed(() => {
  const hit = pdbHits.value[selectedPdbIndex.value]
  return hit?.pdb_id || ''
})

const selectedHit = computed((): PdbHit | undefined => {
  return pdbHits.value[selectedPdbIndex.value] || undefined
})

const onPdbSelectChange = () => {
  // 切换 PDB 时无需额外操作，computed 会自动更新
}

/** 获取蛋白序列（优先 top-level，其次第一个转录本） */
const getProteinSeq = (): string => {
  if (result.value?.protein_seq && result.value.protein_seq !== 'N/A' && result.value.protein_seq !== 'unavailable') {
    return result.value.protein_seq
  }
  if (result.value?.mrna_transcripts && result.value.mrna_transcripts.length > 0) {
    const t = result.value.mrna_transcripts[0]
    if (t?.protein_seq && t.protein_seq !== 'N/A' && t.protein_seq !== 'unavailable') {
      return t.protein_seq
    }
  }
  return ''
}

/** 搜索相似蛋白结构 */
const searchPdbStructures = async (proteinSeq: string) => {
  console.log('=== searchPdbStructures called ===')
  console.log('proteinSeq length:', proteinSeq?.length)
  
  if (!proteinSeq || proteinSeq.length < 10) {
    pdbError.value = 'Protein sequence too short for structure search'
    return
  }

  pdbLoading.value = true
  pdbError.value = ''
  pdbHits.value = []

  try {
    const formData = new FormData()
    formData.append('sequence', `>${result.value?.IDs || 'query'} protein\n${proteinSeq}`)
    formData.append('method', 'rcsb_api')
    console.log('Sending PDB search request...')

    const response = await httpInstance.post('/CottonOGD_api/api/v1/structure/search/', formData)
    const data = response.data !== undefined ? response.data : response
    console.log('PDB search response:', data)

    if (data.error) {
      pdbError.value = data.error
    } else if (data.top_hits && data.top_hits.length > 0) {
      pdbHits.value = data.top_hits
      selectedPdbIndex.value = 0
      console.log('PDB hits found:', pdbHits.value.length, 'first:', pdbHits.value[0])
    } else {
      pdbError.value = 'No similar structures found'
    }
  } catch (e: any) {
    console.error('PDB search error:', e)
    pdbError.value = e.message || 'Failed to search protein structures'
  } finally {
    pdbLoading.value = false
  }
}

// 分页相关
const currentPage = ref(1)
const pageSize = ref(10)

// 弹窗相关状态
const showModal = ref(false)
const modalTitle = ref('')
const modalContent = ref('')
const currentSeqType = ref('')
const currentGeneId = ref('')

// 基因结构图相关
const svgWidth = ref(800)

// 上下游序列长度
const upstreamLength = ref(500)
const downstreamLength = ref(500)

// 基因表达量数据
const expressionData = ref<any[]>([])
const expressionTissues = ref<string[]>([])
const expressionLoading = ref(false)

// 下载相关
const downloadDialogVisible = ref(false)
const downloadForm = ref({
  dataTypes: ['genomic', 'mrna', 'cdna', 'cds', 'protein'],
  format: 'fasta'
})

// 计算属性
const parsedGoAnnotations = computed(() => {
  const goAnnotations = result.value?.gene_go_result || []
  const parsed: { type: string; term: string; id: string; description: string }[] = []

  goAnnotations.forEach((item: any) => {
    if (item && item.go_id) {
      // 如果有完整的GO信息，使用完整信息
      if (item.name && item.namespace) {
        parsed.push({
          type: item.namespace,
          term: item.name,
          id: item.go_id,
          description: item.description || ''
        })
      } else {
        // 如果只有go_id，只显示GO ID
        parsed.push({
          type: 'GO',
          term: 'Click to view details',
          id: item.go_id,
          description: ''
        })
      }
    }
  })

  return parsed
})

// 解析KEGG注释数据
const parsedKeggAnnotations = computed(() => {
  const keggAnnotations = result.value?.gene_kegg_result || []
  const parsed: { id: string; description: string; name: string; ec: string }[] = []

  keggAnnotations.forEach((item: any) => {
    if (item && item.kegg_id) {
      // 如果有完整的KEGG信息，使用完整信息
      if (item.description) {
        parsed.push({
          id: item.kegg_id,
          description: item.description,
          name: item.name || '',
          ec: item.ec_number || ''
        })
      } else {
        // 如果只有kegg_id，只显示KEGG ID
        parsed.push({
          id: item.kegg_id,
          description: 'Click to view details',
          name: item.name || '',
          ec: item.ec_number || ''
        })
      }
    }
  })
  
  return parsed
})

// 模板中使用的GO注释数据
const goAnnotationData = computed(() => {
  return parsedGoAnnotations.value
})

// 模板中使用的KEGG注释数据
const keggAnnotationData = computed(() => {
  return parsedKeggAnnotations.value
})

// GO注释去重（按id去重）
const deduplicatedGoAnnotations = computed(() => {
  const seen = new Set()
  return parsedGoAnnotations.value.filter(item => {
    if (seen.has(item.id)) return false
    seen.add(item.id)
    return true
  })
})

// KEGG注释去重（按id去重）
const deduplicatedKeggAnnotations = computed(() => {
  const seen = new Set()
  return parsedKeggAnnotations.value.filter(item => {
    if (seen.has(item.id)) return false
    seen.add(item.id)
    return true
  })
})

// 注释表格：筛选与统一行结构
const goFilter = ref('')
const keggFilter = ref('')
const otherFilter = ref('')
const sourceFilter = ref<string>('') // 统一来源筛选：eggNOG / InterProScan / UniProt / 其他（空=全部）
// 统一来源筛选选项（eggNOG / InterProScan / UniProt / 现有其他来源）
const sourceFilterOptions = [
  { value: '', label: 'All sources' },
  { value: 'InterProScan', label: 'InterProScan' },
  { value: 'eggNOG', label: 'eggNOG' },
  { value: 'UniProt', label: 'UniProt' },
  { value: 'Other', label: 'Other sources' },
]

// InterProScan 按 Analysis 具体库名筛选：选项由当前基因实际命中的成员库动态生成
// （Pfam/SMART/CDD/PANTHER/MobiDB-lite/...，保留 17 种成员库语义，不同 DB 分开展示）
const analysisFilterOptions = computed(() => {
  const dbs = new Set<string>()
  Object.entries(annotations.value).forEach(([sourceType, list]) => {
    if (sourceType === 'GO_annotation' || sourceType === 'KEGG_annotation') return
    ;(list || []).forEach(row => {
      if ((row.sourceType || '').toLowerCase() === 'interproscan' && row.analysis) {
        dbs.add(row.analysis)
      }
    })
  })
  return Array.from(dbs).sort().map(db => ({ value: db, label: db }))
})

function filterAnnotationRows<T extends Record<string, any>>(rows: T[], keyword: string): T[] {
  const q = keyword.trim().toLowerCase()
  if (!q) return rows
  return rows.filter(row =>
    Object.values(row).some(value => typeof value === 'string' && value.toLowerCase().includes(q))
  )
}

// 注释表：按来源筛选后的统一行（保留原行结构，仅过滤）
const filteredOtherAnnotationRows = computed(() => {
  return filterAnnotationRows(otherAnnotationRows.value, otherFilter.value)
    .filter(row => {
      if (!sourceFilter.value) return true
      const type = (row.sourceType || '').toLowerCase()
      if (sourceFilter.value === 'InterProScan') return type.includes('interproscan')
      if (sourceFilter.value === 'eggNOG') return type.includes('eggnog')
      if (sourceFilter.value === 'UniProt') return type.includes('uniprot')
      if (sourceFilter.value === 'Other') return !type.includes('interproscan') && !type.includes('eggnog') && !type.includes('uniprot')
      return true
    })
})

// 展示行：InterProScan 额外按 Analysis 具体库名过滤（不同 DB 语义分开展示，保留同蛋白全部匹配）
const displayAnnotationRows = computed(() => {
  return filteredOtherAnnotationRows.value.filter(row => {
    if (!analysisFilter.value) return true
    if ((row.sourceType || '').toLowerCase() !== 'interproscan') return true
    return (row.analysis || '') === analysisFilter.value
  })
})

const goNamespaceMeta: Record<string, { label: string; tag: 'primary' | 'success' | 'warning' | 'info' }> = {
  molecular_function: { label: 'Molecular Function', tag: 'primary' },
  biological_process: { label: 'Biological Process', tag: 'success' },
  cellular_component: { label: 'Cellular Component', tag: 'warning' },
}

const goAnnotationRows = computed(() =>
  deduplicatedGoAnnotations.value.map(item => {
    const meta = goNamespaceMeta[item.type] || { label: item.type || 'GO term', tag: 'info' as const }
    return { ...item, namespaceLabel: meta.label, tag: meta.tag }
  })
)

const filteredKeggAnnotationRows = computed(() => filterAnnotationRows(deduplicatedKeggAnnotations.value, keggFilter.value))

// 除 GO / KEGG 外的其他注释（合并成一张表，避免多张表堆叠）
const otherAnnotationRows = computed(() => {
  const rows: any[] = []
  Object.entries(annotations.value).forEach(([sourceType, list]) => {
    if (sourceType === 'GO_annotation' || sourceType === 'KEGG_annotation') return
    ;(list || []).forEach(item => rows.push({ ...item, sourceType }))
  })
  return rows
})

function annotationTagType(sourceType: string): 'primary' | 'success' | 'warning' | 'info' {
  const key = sourceType.toLowerCase()
  if (key.includes('uniprot')) return 'primary'
  if (key.includes('interpro') || key.includes('pfam')) return 'success'
  if (key.includes('eggnog') || key.includes('kegg')) return 'warning'
  return 'info'
}

// 格式化GO类型名称
const formatGoType = (type: string) => {
  if (!type) return ''
  // 将下划线替换为空格，然后首字母大写
  return type
    .split('_')
    .map(word => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase())
    .join(' ')
}

// 三类 GO 展示（BP / MF / CC），显示顺序固定 BP / MF / CC
const GO_CATEGORY_ORDER = ['biological_process', 'molecular_function', 'cellular_component'] as const

/** 类别短码（BP / MF / CC） */
function goCategoryLabel(cat: string): string {
  const short = { biological_process: 'BP', molecular_function: 'MF', cellular_component: 'CC' }[cat]
  return short || cat
}

/** 类别展示标题（使用完整名词，便于用户识别） */
function goCategoryTitle(cat: string): string {
  const key = {
    biological_process: 'biological_process',
    molecular_function: 'molecular_function',
    cellular_component: 'cellular_component',
  }[cat]
  return key ? t(key) : cat
}

/** 类别标签类型（与 goNamespaceMeta 对应） */
function goCategoryTagType(cat: string): 'primary' | 'success' | 'warning' | 'info' {
  const meta = goNamespaceMeta[cat]
  return meta?.tag ?? 'info'
}

/** 按 GO 类别（BP / MF / CC）分组后的筛选结果 */
const filteredGoCategoryGroups = computed<Record<string, { rows: any[] }>>(() => {
  const groups: Record<string, any[]> = {}
  GO_CATEGORY_ORDER.forEach((cat) => {
    groups[cat] = []
  })

  goAnnotationRows.value.forEach(item => {
    const cat = item.type as string
    if (groups[cat]) groups[cat].push(item)
  })

  return GO_CATEGORY_ORDER.reduce((acc, cat) => {
    acc[cat] = { rows: groups[cat] || [] }
    return acc
  }, {} as Record<string, { rows: any[] }>)
})

// 三类 GO 展示的总条数（用于工具栏计数）
const goCategoryGroupsTotal = computed(() => Object.values(filteredGoCategoryGroups.value).reduce((sum, g) => sum + g.rows.length, 0))

// 注释类型到URL模板的映射
// 格式: { 注释类型: { urlTemplate: string, label: string } }
// urlTemplate中可以使用 {id} 作为占位符
const annotationUrlMap: Record<string, { urlTemplate: string; label: string }> = {
  // InterProScan - 蛋白质结构域数据库
  InterProScan: {
    urlTemplate: 'https://www.ebi.ac.uk/interpro/entry/InterPro/{id}',
    label: 'InterPro'
  },
  // UniProt - 蛋白质序列数据库
  UniProt: {
    urlTemplate: 'https://www.uniprot.org/uniprotkb/{id}',
    label: 'UniProt'
  },
  // CDD - Conserved Domain Database
  CDD: {
    urlTemplate: 'https://www.ncbi.nlm.nih.gov/Structure/cdd/cddsrv.cgi?uid={id}',
    label: 'CDD'
  },
  // Pfam - Protein families database
  Pfam: {
    urlTemplate: 'https://pfam.xfam.org/family/{id}',
    label: 'Pfam'
  },
  // GO - Gene Ontology
  GO: {
    urlTemplate: 'https://www.ebi.ac.uk/QuickGO/term/{id}',
    label: 'GO'
  },
  // KEGG - Kyoto Encyclopedia of Genes and Genomes
  KEGG: {
    urlTemplate: 'https://www.genome.jp/dbget-bin/www_bget?ko+{id}',
    label: 'KEGG'
  },
  // SMART - Simple Modular Architecture Research Tool
  SMART: {
    urlTemplate: 'https://smart.embl-heidelberg.de/smart/do_annotation.pl?DOMAIN={id}',
    label: 'SMART'
  },
  // PROSITE - Protein domains and families
  PROSITE: {
    urlTemplate: 'https://prosite.expasy.org/{id}',
    label: 'PROSITE'
  },
  // NCBI Conserved Domain
  NCBI_CDD: {
    urlTemplate: 'https://www.ncbi.nlm.nih.gov/Structure/cdd/cddsrv.cgi?uid={id}',
    label: 'NCBI CDD'
  }
}

// InterProScan 成员库 source 行名（小写）-> 展示名。
// 与后端 CottonOGD/server/annotations/interproscan/config.py 的
// SOURCE_DISPLAY_NAMES 保持一致。
const INTERPROSCAN_SOURCE_DISPLAY: Record<string, string> = {
  interproscan: 'InterPro',
  pfam: 'Pfam',
  smart: 'SMART',
  cdd: 'CDD',
  panther: 'PANTHER',
  prosite: 'PROSITE',
  prints: 'PRINTS',
  pirsf: 'PIRSF',
  ncbifam: 'NCBIfam',
  sfld: 'SFLD',
  hamap: 'HAMAP',
  funfam: 'FunFam',
  pirsr: 'PIRSR',
  'cath-gene3d': 'CATH-Gene3D',
  superfamily: 'SUPERFAMILY',
  'mobidb-lite': 'MobiDB-lite',
  coils: 'Coils',
  signalp: 'SignalP',
  tmhmm: 'TMHMM',
  antifam: 'AntiFam',
  phobius: 'Phobius',
}

// InterProScan 成员库 -> 可按 ID 直接访问的链接
// 参考 https://interpro-documentation.readthedocs.io/en/latest/databases.html
// 2022 年起 Pfam/SMART/PANTHER/PRINTS/PIRSF/NCBIfam/HAMAP/SFLD/SUPERFAMILY
// 等条目由 InterPro 官网托管 -> https://www.ebi.ac.uk/interpro/entry/<db>/<accession>
// 注意 InterPro 中 SUPERFAMILY 的 canonical 是 'ssf'，PROSITE profiles 是 'profile'、
// patterns 是 'prosite'。CDD / PROSITE / CATH-Gene3D 保留各自原生站点。
// MobiDB-lite / COILS 无按 ID 的条目页（ID 形如 mobidb-lite/Coil），只给数据库主页。
const MEMBER_DB_URL_MAP: Record<string, string> = {
  // 各成员库优先用自己的官方站点；SMART/HAMAP 原生站有按 ID 直达入口
  smart: 'http://smart.embl-heidelberg.de/smart/do_annotation.pl?BLAST=DUMMY&ACC={id}',
  panther: 'http://www.pantherdb.org/panther/family/{id}',
  prints: 'https://proteininformationresource.org/prints/',
  pirsf: 'https://proteininformationresource.org/pirsf/{id}',
  ncbifam: 'https://www.ncbi.nlm.nih.gov/protein/?term={id}',
  hamap: 'https://hamap.expasy.org/cgi-bin/unirule/unirule_search.cgi?search={id}&context=HAMAP',
  sfld: 'http://sfld.rbvi.ucsf.edu/archive/django/{id}',
  // AntiFam 原生站无按 ID 页面，走 InterPro 托管条目
  antifam: 'https://www.ebi.ac.uk/interpro/entry/antifam/{id}',
  // Pfam 2022 起由 InterPro 托管（pfam.xfam.org 已停），无独立原生条目站
  pfam: 'https://www.ebi.ac.uk/interpro/entry/pfam/{id}',
  tigrfams: 'https://www.ebi.ac.uk/interpro/entry/tigrfams/{id}',
  // SUPERFAMILY 在 InterPro 中的 canonical 是 ssf
  superfamily: 'https://www.ebi.ac.uk/interpro/entry/ssf/{id}',
  // PIRSR 非 InterPro entry 类型，走 PIR 主页
  pirsr: 'https://proteininformationresource.org/pirsf/',
  // CATH-Gene3D：原生站点按版本号检索（需去掉 G3DSA: 前缀，见 normalizeMemberDbId）
  cath_gene3d: 'https://www.cathdb.info/search/by_text?q={id}',
  gene3d: 'https://www.cathdb.info/search/by_text?q={id}',
  // CDD：NCBI CDD 检索页
  cdd: 'https://www.ncbi.nlm.nih.gov/cdd/?term={id}',
  // PROSITE：patterns / profiles 均用 expasy 条目页
  prosite_profiles: 'https://prosite.expasy.org/{id}',
  prosite_patterns: 'https://prosite.expasy.org/{id}',
  prosite: 'https://prosite.expasy.org/{id}',
  // 无按 ID 条目页的成员库：给数据库主页
  mobidb_lite: 'http://old.protein.bio.unipd.it/mobidblite/',
  mobidblite: 'http://old.protein.bio.unipd.it/mobidblite/',
  coils: 'http://www.ebi.ac.uk/interpro/entry/coils/',
  signalp: 'http://www.ebi.ac.uk/interpro/entry/signalp_e/',
  tmhmm: 'http://www.ebi.ac.uk/interpro/entry/tmbed/',
  phobius: 'http://www.ebi.ac.uk/interpro/entry/phobius/',
  funfam: 'http://www.ebi.ac.uk/interpro/entry/cathfunfam/',
}

// 部分成员库的 ID 需要预处理后才能在目标站点检索
// CATH-Gene3D 的 accession 形如 G3DSA:1.25.40.10，CATH 站点按版本号检索
const normalizeMemberDbId = (db: string, id: string): string =>
  String(id || '').replace(/^G3DSA:/i, '')

// 归一化成员库名：小写、去空格与连字符 -> 下划线
const normalizeMemberDb = (db: string): string =>
  String(db || '').trim().toLowerCase().replace(/[\s-]+/g, '_')

// 获取注释的URL链接：按来源解析。InterProScan 行的 annotationType 即
// 成员库名（analysis，如 Pfam/CATH-Gene3D/PIRSR），IPR accession 单独走 InterPro。
const getAnnotationUrl = (annotationType: string, annotationId: string): string | null => {
  if (!annotationId) return null

  // 1) InterPro accession（IPRxxxxxx）永远走 InterPro 官方条目页
  if (/^IPR\d{6}$/.test(annotationId)) {
    return annotationUrlMap.InterProScan.urlTemplate.replace('{id}', annotationId)
  }

  // 2) 按成员库名（analysis）匹配
  const key = normalizeMemberDb(annotationType)
  if (key && MEMBER_DB_URL_MAP[key] !== undefined) {
    const url = MEMBER_DB_URL_MAP[key]
    if (!url) return null
    // CATH-Gene3D accession 带 G3DSA: 前缀，检索时去掉；其它成员库原样替换
    const targetId = (key === 'cath_gene3d' || key === 'gene3d')
      ? normalizeMemberDbId(key, annotationId)
      : annotationId
    // 没有 {id} 占位符的站点（如 PIRSR 主页）直接返回原 URL
    return url.includes('{id}')
      ? url.replace('{id}', encodeURIComponent(targetId))
      : url
  }

  // 3) 其它来源（UniProt / GO / KEGG / eggNOG…）走既有映射
  if (annotationUrlMap[annotationType]) {
    return annotationUrlMap[annotationType].urlTemplate.replace('{id}', annotationId)
  }
  const matchedKey = Object.keys(annotationUrlMap).find(k => k.toLowerCase() === key)
  if (matchedKey) return annotationUrlMap[matchedKey].urlTemplate.replace('{id}', annotationId)

  // 4) 兜底：按 ID 格式探测（GO/KEGG/UniProt 等）
  const identifiedType = detectAnnotationType(annotationId, '')
  if (identifiedType && annotationUrlMap[identifiedType]) {
    return annotationUrlMap[identifiedType].urlTemplate.replace('{id}', annotationId)
  }
  return null
}

// 获取注释类型的显示名称
const getAnnotationLabel = (annotationType: string): string => {
  if (annotationUrlMap[annotationType]) {
    return annotationUrlMap[annotationType].label
  }
  
  const lowerType = annotationType.toLowerCase()
  const matchedKey = Object.keys(annotationUrlMap).find(key => key.toLowerCase() === lowerType)
  if (matchedKey && annotationUrlMap[matchedKey]) {
    return annotationUrlMap[matchedKey].label
  }
  
  return annotationType
    .split('_')
    .map(word => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase())
    .join(' ')
}

// 当前选择的转录本
const currentTranscript = computed(() => {
  if (!result.value || !result.value.mrna_transcripts || result.value.mrna_transcripts.length === 0) {
    return null
  }
  return result.value.mrna_transcripts[selectedTranscriptIndex.value]
})

// 转录本数量
const hasMultipleTranscripts = computed(() => {
  return result.value && result.value.mrna_transcripts && result.value.mrna_transcripts.length > 1
})

// 当前页GFF数据
const currentPageGffData = computed(() => {
  const start = (currentPage.value - 1) * pageSize.value
  const end = start + pageSize.value
  return currentTranscriptGffData.value.slice(start, end)
})

// 当前转录本的GFF数据
const currentTranscriptGffData = computed(() => {
  if (!gffData.value || gffData.value.length === 0) {
    return []
  }

  let currentId: string | null = null
  if (currentTranscript.value && currentTranscript.value.id) {
    currentId = currentTranscript.value.id
  } else if (result.value && result.value.geneid) {
    currentId = result.value.geneid
  } else if (result.value && result.value.id) {
    currentId = result.value.id
  }

  if (!currentId) {
    return sortGffRows(gffData.value)
  }

  const filtered = gffData.value.filter((item: GffItem) => {
    if (item.type && item.type.toLowerCase() === 'gene') {
      return true
    }
    if (item.attributes && currentId) {
      return item.attributes.indexOf(currentId) !== -1
    }
    return false
  })

  return sortGffRows(filtered)
})

/** 从 GFF attributes 中取指定键的值（如 ID/Parent） */
function parseGffAttr(attrs: string | undefined, key: string): string {
  if (!attrs) return ''
  for (const part of attrs.split(';')) {
    const idx = part.indexOf('=')
    if (idx === -1) continue
    if (part.slice(0, idx).trim() === key) return part.slice(idx + 1).trim()
  }
  return ''
}

/**
 * GFF 排序（层级）：
 * 1. 先所有 gene 行（按 start 升序）；
 * 2. 其余按 mRNA 分组：每条 mRNA 行后紧跟 Parent=该 mRNA 的子 feature（exon/CDS/UTR 等），
 *    然后进入下一条 mRNA；
 * 3. 无法归入某 mRNA 的剩余 feature 按 start 追加在最后。
 */
function sortGffRows(rows: GffItem[]): GffItem[] {
  const byStart = (a: GffItem, b: GffItem) =>
    (Number(a.start) || 0) - (Number(b.start) || 0)
  const isType = (r: GffItem, t: string) => (r.type || '').toLowerCase() === t

  const genes = rows.filter(r => isType(r, 'gene')).sort(byStart)
  const mrnas = rows.filter(r => isType(r, 'mrna')).sort(byStart)
  const mrnaIds = new Set(
    mrnas.map(m => parseGffAttr(m.attributes, 'ID')).filter(Boolean)
  )

  const childrenByParent = new Map<string, GffItem[]>()
  const rest: GffItem[] = []
  for (const r of rows) {
    if (isType(r, 'gene') || isType(r, 'mrna')) continue
    const parent = parseGffAttr(r.attributes, 'Parent')
    if (parent && mrnaIds.has(parent)) {
      const arr = childrenByParent.get(parent) || []
      arr.push(r)
      childrenByParent.set(parent, arr)
    } else {
      rest.push(r)
    }
  }

  const out: GffItem[] = [...genes]
  for (const m of mrnas) {
    out.push(m)
    const kids = childrenByParent.get(parseGffAttr(m.attributes, 'ID')) || []
    out.push(...kids.sort(byStart))
  }
  out.push(...rest.sort(byStart))
  return out
}

// 注释交集数据
const intersectionAnnotations = computed(() => {
  const go = parsedGoAnnotations.value.slice(0, 10)
  const kegg = parsedKeggAnnotations.value.slice(0, 10)
  
  const other: Annotation[] = []
  for (const [type, items] of Object.entries(annotations.value)) {
    if (type !== 'GO_annotation' && type !== 'KEGG_annotation' && items.length > 0) {
      other.push(...items.slice(0, 5))
    }
  }
  
  return { go, kegg, other }
})

// 是否为空注释
const isEmptyAnnotations = computed(() => {
  return intersectionAnnotations.value.go.length === 0 && 
         intersectionAnnotations.value.kegg.length === 0 && 
         intersectionAnnotations.value.other.length === 0
})

// 方法
const handleLengthChange = (eventData: { upstreamLength: number; downstreamLength: number }) => {
  const { upstreamLength: newUpstream, downstreamLength: newDownstream } = eventData
  upstreamLength.value = newUpstream
  downstreamLength.value = newDownstream
  geneSearchStore.clearSequenceCache()
}

// 根据annotation_id格式识别数据库类型
const detectAnnotationType = (annotationId: string, existingType: string): string => {
  if (!annotationId) return existingType
  
  // UniProt ID格式
  if (/^[A-N,R-Z][0-9][A-Z0-9]{3}[0-9]|[O,P][0-9][A-Z0-9]{4}[0-9]$/.test(annotationId)) {
    return 'UniProt'
  }
  
  // InterPro ID格式
  if (/^IPR\d{6}$/.test(annotationId)) {
    return 'InterProScan'
  }
  
  // Pfam ID格式
  if (/^PF\d{5}$/.test(annotationId)) {
    return 'Pfam'
  }
  
  // CDD ID格式
  if (/^cd\d{5}$/.test(annotationId)) {
    return 'CDD'
  }
  
  // SMART ID格式
  if (/^SM0\d{5}$/.test(annotationId)) {
    return 'SMART'
  }
  
  // PROSITE ID格式
  if (/^(PS\d{5}|PDOC\d{5})$/.test(annotationId)) {
    return 'PROSITE'
  }
  
  return existingType
}

const processAnnotations = (geneidResult: any[]) => {
  const newAnnotations: Record<string, Annotation[]> = {}
  if (Array.isArray(geneidResult)) {
    geneidResult.forEach(item => {
      // 优先从嵌套的source对象获取类型（如 {"name": "uniprot"} / {"name": "pfam"} / {"name": "eggnog"}）
      let annotationSource = ''
      let sourceLevel = ''
      if (item.source && item.source.name) {
        annotationSource = item.source.name
      }
      if (item.source && item.source.level) {
        sourceLevel = String(item.source.level)
      }
      // 如果没有从source获取到，再尝试其他字段
      if (!annotationSource) {
        annotationSource = item.annotation_source || item.annoation_source || item.type || ''
      }

      // gene_annotation_v2 经 get_annotation 返回的嵌套结构：
      //   item.annotation = { annotation_id, description, protein_name, other_info:{evalue,score,hit_rank,extra}, ...}
      // 其中 extra 是 JSON 字符串（domain: {database,ipr_id,ipr_desc,query_internal}；
      //                          eggnog: {query,evalue,...}）。这里统一解析，按来源提取字段。
      const inner: any = item.annotation && typeof item.annotation === 'object' ? item.annotation : null
      const otherInfo = (inner && inner.other_info && typeof inner.other_info === 'object')
        ? inner.other_info : null
      let extraObj: Record<string, any> | null = null
      const rawExtra = otherInfo ? otherInfo.extra : null
      if (rawExtra && typeof rawExtra === 'object') {
        extraObj = rawExtra as Record<string, any>
      } else if (rawExtra && typeof rawExtra === 'string') {
        try { extraObj = JSON.parse(rawExtra) } catch { /* 非合法 JSON，忽略 */ }
      }

      let annotationText = inner ? (inner.description || inner.protein_name || '') : (item.annotation as any)
      let extractedAnnotationId = (inner ? inner.annotation_id : null) || item.annotation_id || item.annoation_id

      // 兼容：annotation 仍可能是字符串/JSON（旧路径）
      if (annotationText && typeof annotationText === 'string' && annotationText.startsWith('{')) {
        let parsedAnnotation: any = null
        try { parsedAnnotation = JSON.parse(annotationText) } catch { /* 非合法 JSON */ }
        if (parsedAnnotation) {
          if (parsedAnnotation.annotation_id || parsedAnnotation.id) {
            extractedAnnotationId = parsedAnnotation.annotation_id || parsedAnnotation.id
          }
          if (parsedAnnotation.description) {
            annotationText = parsedAnnotation.description
          } else if (parsedAnnotation.protein_name) {
            annotationText = parsedAnnotation.protein_name
          }
        }
      }

      // ===== 按来源归一化为统一展示类型，并提取来源特有字段 =====
      // InterProScan：每个成员库各有一行 annotation_source（pfam/cdd/smart/...），
      //   级别在 source.level（L1=InterPro IPR，L2=域/家族，L3=结构分类）；
      //   extra 只保留 {"ipr": "IPR..."} 关联，无 database/ipr_desc 字段。
      // eggNOG：后端 source 名为 "eggnog"，真实 evalue/score 在 other_info，extra.query 为蛋白
      const srcLower = annotationSource.toLowerCase()
      let displayType = annotationSource
      let analysisDb = ''      // InterProScan 具体库名
      let iprId = ''           // InterPro accession
      let iprDesc = ''         // InterPro 描述
      let eggnogQuery = ''
      let evalue: number | string | undefined = otherInfo ? otherInfo.evalue : undefined
      let score: number | string | undefined = otherInfo ? otherInfo.score : undefined

      if (sourceLevel === 'L1' || sourceLevel === 'L2' || sourceLevel === 'L3') {
        // InterProScan 系来源：source 名即成员库名
        displayType = 'InterProScan'
        analysisDb = INTERPROSCAN_SOURCE_DISPLAY[srcLower] || annotationSource
        iprId = (extraObj && (extraObj.ipr || extraObj.ipr_id)) || ''
        // L1（IPR）行：accession 本身即 IPR
        if (!iprId && sourceLevel === 'L1' && /^IPR\d{6}$/.test(extractedAnnotationId || '')) {
          iprId = extractedAnnotationId
        }
        // 具体库名作为来源标签（Pfam/SMART/CDD/PANTHER/...），保留成员库语义
        if (sourceLevel !== 'L1' && analysisDb) displayType = analysisDb
        // L1（IPR）行的 accession 即 IPR；L2/L3 行的 accession 是签名，
        // IPR 只作为附加关联（interpro_accession 字段），不覆盖签名 ID
        if (sourceLevel === 'L1' && /^IPR\d{6}$/.test(extractedAnnotationId || '')) {
          iprId = extractedAnnotationId
        }
        // 注释文本：优先 InterPro 描述，其次签名描述
        if (!annotationText) annotationText = iprDesc || inner?.name || ''
      } else if (srcLower === 'domain' || srcLower === 'interproscan' || srcLower === 'interpro') {
        // 兼容旧 domain 单一来源（存量数据）
        displayType = 'InterProScan'
        analysisDb = (extraObj && extraObj.database) || ''
        iprId = (extraObj && extraObj.ipr_id) || ''
        iprDesc = (extraObj && extraObj.ipr_desc) || ''
        if (analysisDb) displayType = analysisDb
        if (iprId) extractedAnnotationId = iprId
        if (!annotationText) annotationText = iprDesc || inner?.name || ''
      } else if (srcLower === 'eggnog') {
        displayType = 'eggNOG'
        eggnogQuery = (extraObj && extraObj.query) || ''
        if (eggnogQuery && !annotationText) annotationText = 'eggNOG annotation'
      } else if (srcLower === 'uniprot') {
        displayType = 'UniProt'
      }

      // 如果有GO特定字段，标记为GO类型
      if (item.go_id) {
        displayType = 'GO_annotation'
      }
      // 如果有KEGG特定字段，标记为KEGG类型
      else if (item.kegg_id) {
        displayType = 'KEGG_annotation'
      }

      // 根据annotation_id自动检测类型（如果还没有确定类型）
      if (!displayType && extractedAnnotationId) {
        displayType = detectAnnotationType(extractedAnnotationId, '')
      }
      if (!displayType) displayType = 'other'

      if (annotationText || extractedAnnotationId) {
        if (!newAnnotations[displayType]) {
          newAnnotations[displayType] = []
        }
        const arr = newAnnotations[displayType]
        if (arr) {
          arr.push({
            annotation: annotationText || extractedAnnotationId || '',
            annotation_id: extractedAnnotationId,
            annotation_source: displayType,
            geneid_id: item.geneid_id,
            genome_id: item.genome_id,
            id_id: item.id_id,
            id: item.id,
            type: item.type,
            // 统一来源类型（eggNOG / InterProScan / UniProt / 其他），用于来源筛选
            sourceType: sourceLevel === 'L1' || sourceLevel === 'L2' || sourceLevel === 'L3'
              || srcLower === 'domain' || srcLower === 'interproscan' || srcLower === 'interpro'
              ? 'InterProScan'
              : (srcLower === 'eggnog' ? 'eggNOG' : (srcLower === 'uniprot' ? 'UniProt' : displayType)),
            // InterProScan 具体库名（Analysis 筛选 + 结构示意图分色）
            analysis: analysisDb,
            analysisClass: analysisDb,
            // InterPro accession / 描述（描述由 enrichAnnotations 从字典回填）
            interpro_accession: iprId,
            interpro_desc: iprDesc,
            // InterProScan 级别（L1=IPR / L2=域家族 / L3=结构分类），来自 source.level
            interpro_level: sourceLevel || undefined,
            // eggNOG 蛋白
            query: eggnogQuery,
            evalue,
            score,
            // 原始 extra（详情展开用，只读，不改动分析流程）
            extra: extraObj || undefined,
            go_id: item.go_id,
            go_type: item.go_type,
            go_description: item.go_description,
            kegg_id: item.kegg_id,
            kegg_type: item.kegg_type,
            kegg_description: item.kegg_description
          })
        }
      }
    })
  }
  // 同一基因重复请求/同源源多次注入时去重（按 id_id + annotation_id + annotation）
  for (const key of Object.keys(newAnnotations)) {
    const seen = new Set<string>()
    newAnnotations[key] = newAnnotations[key].filter(row => {
      const sig = `${row.id_id ?? ''}|${row.annotation_id ?? ''}|${row.annotation ?? ''}`
      if (seen.has(sig)) return false
      seen.add(sig)
      return true
    })
  }
  annotations.value = newAnnotations
}

/** 合并注释时去重，避免同一基因多次加载产生重复行 */
const mergeAnnotations = (type: string, incoming: Annotation[]) => {
  const existing = annotations.value[type] || []
  const seen = new Set(existing.map(row => `${row.id_id ?? ''}|${row.annotation_id ?? ''}|${row.annotation ?? ''}`))
  const fresh = incoming.filter(row => {
    const sig = `${row.id_id ?? ''}|${row.annotation_id ?? ''}|${row.annotation ?? ''}`
    if (seen.has(sig)) return false
    seen.add(sig)
    return true
  })
  annotations.value[type] = [...existing, ...fresh]
}

/** 注释表格展示文本：字典 name/description（优先级高于原始 annotation） */
function dictText(row: Annotation): string {
  return (row.dict_name || '') + (row.dict_description ? ` — ${row.dict_description}` : '')
}

/** 是否有可展示的原始 annotation（与 ID 列不同时才有意义） */
function rawAnnotation(row: Annotation): string {
  return row.annotation || ''
}

/** 原始 annotation 是否与字典 name/description 重复（避免三行重复展示） */
function isDuplicate(row: Annotation): boolean {
  if (!row.annotation || !row.annotation_id) return false
  const dict = dictText(row)
  if (!dict) return false
  return row.annotation === dict || dict.includes(row.annotation)
}

/**
 * 注释字典补全：按来源批量查询 SQLite 注释描述索引，
 * 把字典里的 name/description 写回注释行（索引未就绪时后端返回 missing，静默保留原显示）。
 */
const enrichAnnotations = async () => {
  // 按字典来源收集 accession（来源 -> {row, accession}）
  // 注：annotations.value 的 key 现在是具体来源（InterProScan 下为 Pfam/PANTHER/... 等库名，
  // eggNOG/UniProt 为统一名），需用每行的 sourceType（InterProScan/eggNOG/UniProt）映射到字典来源。
  const bySource: Record<string, { rows: Annotation[]; accessions: string[] }> = {}
  Object.entries(annotations.value).forEach(([sourceType, list]) => {
    if (sourceType === 'GO_annotation' || sourceType === 'KEGG_annotation') return
    ;(list || []).forEach(row => {
      const dictSource = mapDictionarySource(row.sourceType || sourceType)
      if (!dictSource) return
      const acc = row.annotation_id
      if (!acc) return
      const bucket = bySource[dictSource] || (bySource[dictSource] = { rows: [], accessions: [] })
      bucket.rows.push(row)
      bucket.accessions.push(acc)
    })
  })

  await Promise.all(Object.entries(bySource).map(async ([dictSource, bucket]) => {
    // 去重，控制单次请求规模
    const unique = Array.from(new Set(bucket.accessions))
    if (!unique.length) return
    const res = await getDictionaryEntries({ source: dictSource, accessions: unique })
    const payload = 'data' in res && res.data ? res.data : (res as unknown as typeof res extends { data: infer D } ? D : never)
    const entryMap = new Map<string, DictionaryEntry>()
    ;(payload?.results || []).forEach(e => entryMap.set(e.accession, e))
    bucket.rows.forEach(row => {
      const entry = entryMap.get(row.annotation_id || '')
      if (entry) {
        row.dict_name = entry.name || ''
        row.dict_description = entry.description || ''
      }
    })
  }))
}

/** InterProScan 17 种来源 -> 分色（不同 DB 语义分色，结构示意图按来源分色展示） */
const interproScanDbColor = (db: string): string => {
  const key = (db || '').toLowerCase()
  const colorMap: Record<string, string> = {
    // 蛋白家族/结构域
    'pfam': '#3a6ea5',
    'smart': '#2c5282',
    'cdd': '#7297bd',
    'gene3d': '#9c4221',
    'superfamily': '#6c757d',
    'panther': '#2f855a',
    'pirsf': '#b7791f',
    'ncbifam': '#198754',
    // 保守位点/序列模式
    'pirs': '#9c4221',
    'prosite': '#6c757d',
    'prints': '#2f855a',
    // 蛋白特征预测
    'mobidb_lite': '#198754',
    'coils': '#7297bd',
    // 酶功能分类 / 其他 / 质量控制
    'sfld': '#b7791f',
    'interproscan': '#6c757d',
    'antifam': '#d63384',
  }
  return colorMap[key] || '#868e96'
}

/** InterProScan 详情展开（15 列匹配 + XML 补充 + 结构示意图，任务四/五） */
const interproscanDetailSelected = ref<any>(null)
const interproscanDetailVisible = ref(false)

function expandInterproscanDetail(row: any) {
  interproscanDetailSelected.value = row
  interproscanDetailVisible.value = true
}

/** InterProScan 详情展开对话框（只读展示，不改动分析流程） */
const interproscanDetailDialog = reactive({
  showModal: ref(false),
  modalTitle: ref('InterProScan detail'),
  modalContent: ref(''),
})

/**
 * 基因级 InterProScan 真实坐标补充加载（只读查询，按 gene_id 缓存，不同基因独立关联）。
 *
 * 主数据已由 processAnnotations 从 geneid_result（gene_annotation_v2）解析得到：
 *   - InterProScan(domain)：具体库名(Pfam/PANTHER/...)/InterPro accession/描述，但无 Start/Stop
 *   - eggNOG：真实 evalue/score + 蛋白 query
 *   - UniProt：accession/描述
 * gene_annotation_v2 的 domain 记录未存储 Start/Stop 坐标（导入脚本只存
 * {database,ipr_id,ipr_desc,query_internal}），唯一带坐标的 result.tsv 产物已不在磁盘且
 * 其蛋白(rna-XM_)无法映射到基因 geneid，因此真实坐标结构示意图在现有数据下不可得，
 * 不重跑注释程序（任务约束）。这里仅当只读坐标接口返回真实匹配时补充坐标到对应行，
 * 否则保留 processAnnotations 的结果（无坐标时结构示意图列显示"无坐标"提示）。
 */
async function loadGeneLevelAnnotations(geneId: string) {
  if (!geneId) return
  const key = geneId

  // 只读坐标补充：仅当接口返回真实 Start/Stop 匹配时，把坐标回填到已存在的 InterProScan 行。
  // 当前数据下该接口对基因返回空（found=false/无 matches），属正常状态，不报错、不改写主数据。
  try {
    const res = await getGeneInterproscanMatches(geneId)
    const payload = 'data' in res && res.data ? res.data : (res as unknown as Record<string, any>)
    const matches: any[] = Array.isArray(payload?.matches) ? payload.matches : []
    if (matches.length) {
      // 按签名 accession 建立坐标索引，回填到 processAnnotations 已生成的 InterProScan 行
      const coordByAcc = new Map<string, any[]>()
      for (const m of matches) {
        const acc = m.signature_accession || m.interpro_accession
        if (!acc) continue
        if (!coordByAcc.has(acc)) coordByAcc.set(acc, [])
        coordByAcc.get(acc)!.push(m)
      }
      Object.entries(annotations.value).forEach(([sourceType, list]) => {
        ;(list || []).forEach(row => {
          if ((row.sourceType || '').toLowerCase() !== 'interproscan') return
          const ms = coordByAcc.get(row.annotation_id || '')
          if (!ms || !ms.length) return
          // 回填首个匹配的真实坐标 + 结构示意图数据（按来源分色，真实 Start/Stop）
          const first = ms[0]
          row.start = first.start
          row.stop = first.stop
          row.sequence_length = first.sequence_length
          row.structureData = ms.map(mm => ({
            db: mm.analysis,
            signature: mm.signature_accession || mm.interpro_accession,
            signature_desc: mm.signature_description || mm.interpro_description,
            interpro_accession: mm.interpro_accession,
            interpro_desc: mm.interpro_description,
            start: mm.start,
            stop: mm.stop,
            length: mm.sequence_length,
          }))
        })
      })
      geneInterproscanCache.value[key] = {
        found: true,
        db_id: payload.db_id,
        protein_accessions: payload.protein_accessions,
        total_matches: payload.total_matches,
        source: payload.source,
        missing_reason: payload.missing_reason,
        analyses: Array.from(new Set(matches.map((m: any) => m.analysis).filter(Boolean))).sort(),
      }
    } else {
      geneInterproscanCache.value[key] = { found: false, missing_reason: payload?.missing_reason || 'NO_INTERPROSCAN_MATCHES' }
    }
  } catch (e: any) {
    geneInterproscanFailed.value[key] = 'INTERPROSCAN_QUERY_FAILED:' + (e?.message || 'unknown')
    // 坐标查询失败不影响主注释展示（processAnnotations 的结果保留）
  }
}

const fetchGeneData = async (db_id: string) => {
  const loadingTimeout = setTimeout(() => {
    isLoading.value = true
  }, 300)
  
  errorMessage.value = ''
  selectedTranscriptIndex.value = 0

  // 重置所有数据，避免使用旧数据
  result.value = null
  annotations.value = {}
  geneInterproscanCache.value = {}
  geneInterproscanFailed.value = {}
  interproscanDetailRows.value = []
  interproscanStructureData.value = []
  selectedDetailRowKey.value = ''
  analysisFilter.value = ''

  try {
    const navigationData = navigationStore.getNavigationData('geneDetail')
    // 检查缓存数据是否属于当前请求的基因
    const isSameGene = navigationData && navigationData.dbId === db_id
    const needFetchFromBackend = !navigationData || !navigationData.results || !navigationData.results.jbrowse_url || !isSameGene
    
    if (navigationData && navigationData.results && !needFetchFromBackend) {
      console.log(`=== 使用缓存数据，db_id: ${db_id} ===`)
      clearTimeout(loadingTimeout)
      result.value = navigationData.results
      
      if (navigationData.results.geneid_result && Array.isArray(navigationData.results.geneid_result)) {
        processAnnotations(navigationData.results.geneid_result)
      } else {
        processAnnotations([])
      }
      // 字典补全注释 name/description（失败静默保留原显示）
      enrichAnnotations()
      
      jbrowse_url.value = navigationData.results.jbrowse_url || ''
      gffData.value = navigationData.results.gff_data || []
      hasGffData.value = gffData.value.length > 0
      currentPage.value = 1
      
      if (gffData.value.length > 0 && gffData.value[0]) {
        console.log('gffData from navigation[0] fields:', Object.keys(gffData.value[0] || {}))
        console.log('gffData from navigation[0] score/value:', gffData.value[0]?.score, gffData.value[0]?.value)
        console.log('gffData from navigation[0] strand:', gffData.value[0]?.strand)
      }
      
      const geneId = result.value?.IDs
      if (geneId) {
        loadExpressionData(geneId, undefined, db_id)
      }
      // 搜索蛋白 3D 结构
      const proteinSeq = getProteinSeq()
      if (proteinSeq) {
        searchPdbStructures(proteinSeq)
      } else {
        console.log('No protein_seq found in result or transcripts')
      }
    } else {
      console.log('=== 开始获取基因数据 ===')
      console.log('db_id:', db_id)
      
      try {
        const response = await httpInstance.post('/CottonOGD_api/api/v1/genes/lookup/', {
          db_id: db_id,
          // v1 统一入口：mode=detail 返回基因详情
          mode: 'detail',
        }) as any
        // v1 把详情放在 data.detail，旧代码读 results 字段，这里对齐字段名。
        // 注意：v1 同时返回 results（命中列表），mode=detail 时详情以 detail 为准。
        if (response && response.detail) {
          response.results = response.detail
        }
        console.log('response 对象:', response)
        console.log('response 类型:', typeof response)
        
        const data = response.data !== undefined ? response.data : response
        console.log('数据对象:', data)
        console.log('数据类型:', typeof data)
        console.log('data.results 存在:', data && !!data.results)
        
        if (data && data.results) {
          console.log('开始解析JSON:', data.results)
          let parsedResult: Result
          try {
            // 后端可能返回 JSON 字符串或已解析的对象，两种形态均兼容
            parsedResult =
              typeof data.results === 'string' ? JSON.parse(data.results) : data.results
            result.value = parsedResult
            console.log('JSON解析成功:', result.value)
            console.log('result.value.geneid_result:', parsedResult.geneid_result)
            console.log('result.value.gene_go_result:', parsedResult.gene_go_result)
            console.log('result.value.gene_kegg_result:', parsedResult.gene_kegg_result)
            console.log('parsedGoAnnotations:', parsedGoAnnotations.value)
            console.log('parsedKeggAnnotations:', parsedKeggAnnotations.value)
          } catch (parseError) {
            console.error('JSON解析失败:', parseError)
            throw new Error('Failed to parse gene data')
          }

          if (parsedResult.geneid_result && Array.isArray(parsedResult.geneid_result)) {
            processAnnotations(parsedResult.geneid_result)
          }

          if (parsedResult.gene_go_result && parsedResult.gene_go_result.length > 0) {
            mergeAnnotations('GO_annotation', parsedResult.gene_go_result.map((item: any) => ({
              annotation: `${item.go_type}: ${item.go_description} (${item.go_id})`,
              annotation_id: item.go_id,
              annotation_source: 'GO_annotation',
              geneid_id: item.geneid_id,
              genome_id: item.genome_id,
              id_id: item.id_id
            })))
          }

          if (parsedResult.gene_kegg_result && parsedResult.gene_kegg_result.length > 0) {
            mergeAnnotations('KEGG_annotation', parsedResult.gene_kegg_result.map((item: any) => ({
              annotation: `${item.kegg_type}: ${item.kegg_description} (${item.kegg_id})`,
              annotation_id: item.kegg_id,
              annotation_source: 'KEGG_annotation',
              geneid_id: item.geneid_id,
              genome_id: item.genome_id,
              id_id: item.id_id
            })))
          }

          // 字典补全注释 name/description（失败静默保留原显示）
          enrichAnnotations()

          jbrowse_url.value = parsedResult.jbrowse_url || ''
        } else {
          throw new Error('No gene information found')
        }
        // 从gff_data中提取strand信息（基因类型）
        const currentResult = result.value
        if (currentResult) {
          if (currentResult.gff_data && Array.isArray(currentResult.gff_data)) {
            const geneItem = currentResult.gff_data.find((item: any) => item.type && item.type.toLowerCase() === 'gene')
            if (geneItem && geneItem.strand) {
              currentResult.strand = geneItem.strand
            }
          }
          gffData.value = currentResult.gff_data || []
          hasGffData.value = gffData.value.length > 0
          currentPage.value = 1

          if (gffData.value.length > 0 && gffData.value[0]) {
            console.log('gffData[0] fields:', Object.keys(gffData.value[0] || {}))
            console.log('gffData[0] score/value:', gffData.value[0]?.score, gffData.value[0]?.value)
            console.log('gffData[0] strand:', gffData.value[0]?.strand)
          }
        }
        
        if (result.value) {
          navigationStore.setNavigationData('geneDetail', {
            results: {
              ...result.value,
              jbrowse_url: jbrowse_url.value,
              gff_data: gffData.value
            },
            dbId: db_id
          })
          
          const geneId = result.value?.IDs
          if (geneId) {
            loadExpressionData(geneId, undefined, db_id)
          }
          // 搜索蛋白 3D 结构
          const proteinSeq = getProteinSeq()
          if (proteinSeq) {
            searchPdbStructures(proteinSeq)
          } else {
            console.log('No protein_seq found in result or transcripts')
          }
        }
        
        // 基因数据就绪后加载基因级 InterProScan / eggNOG 只读注释（按 gene_id 缓存，各基因独立关联）
        const readyGeneId = result.value?.IDs
        if (readyGeneId) {
          loadGeneLevelAnnotations(readyGeneId)
        }

        clearTimeout(loadingTimeout)
      } catch (requestError) {
        console.error('请求失败:', requestError)
        throw requestError
      }
                                
    }
  } catch (error: any) {
    clearTimeout(loadingTimeout)
    errorMessage.value = error.message
    console.error('获取基因数据错误:', error)
  } finally {
    isLoading.value = false
  }
}

const loadExpressionData = async (geneId: string, tissue?: string, db_id?: string) => {
  console.log('=== 开始加载Expression数据 ===')
  console.log('geneId:', geneId, 'tissue:', tissue, 'db_id:', db_id)
  
  expressionLoading.value = true
  try {
    // v1 表达接口：db_id 优先，否则 gene_id + genome_id；返回逐样本表达矩阵
    const body: Record<string, any> = {}
    if (db_id) {
      body.db_id = db_id
    } else {
      body.gene_id = geneId
      body.genome_id = (result.value as any)?.genome_id || ''
    }
    if (tissue) body.tissue = tissue

    const data: any = await httpInstance.post(
      '/CottonOGD_api/api/v1/expression/heatmap/',
      body
    )
    // http 拦截器已解包信封，data 即 {expression, genes, tissues, heatmap_image}
    const rows = Array.isArray(data?.expression) ? data.expression : []
    expressionData.value = rows
    expressionTissues.value = Array.isArray(data?.tissues) ? data.tissues : []
    console.log('Expression数据设置成功:', rows.length, '行 /',
                expressionTissues.value.length, '个样本')
  } catch (error) {
    console.error('获取基因表达数据失败:', error)
    expressionData.value = []
    expressionTissues.value = []
  } finally {
    expressionLoading.value = false
  }
}

const switchTranscript = (index: number) => {
  selectedTranscriptIndex.value = index
}

const showSequenceModal = (title: string, content: string, seqType: string, geneId: string) => {
  modalTitle.value = title
  modalContent.value = content
  currentSeqType.value = seqType
  currentGeneId.value = geneId
  showModal.value = true
}

const handleShowSequence = async (eventData: { type: string; title: string; content: string; id: string }) => {
  const { type, title, content, id } = eventData

  const realGeneId = result.value?.IDs || ''
  const mrnaid = currentTranscript.value?.id || id
  const upLen = upstreamLength.value
  const downLen = downstreamLength.value

  try {
    let fastaContent = ''
    let seq = content
    let isFromContent = true
    
    if (!seq) {
      isFromContent = false
      seq = await geneSearchStore.fetchSequence(realGeneId, mrnaid, type, upLen, downLen)
    }
    
    if (seq && seq !== 'Sequence not found' && seq !== 'N/A') {
      const headerId = type === 'genomic' ? realGeneId : mrnaid
      
      let processedSeq = seq
      if (type === 'upstream') {
        const startIndex = Math.max(0, seq.length - upLen)
        processedSeq = seq.slice(startIndex, seq.length)
      } else if (type === 'downstream') {
        processedSeq = seq.slice(0, downLen)
      }
      
      const lengthInfo = (type === 'upstream' || type === 'downstream') ? ` (${processedSeq.length}bp)` : ''
      fastaContent = `>${headerId} ${type}${lengthInfo}\n${processedSeq}\n`
    } else {
      fastaContent = seq
    }

    showSequenceModal(
      title,
      fastaContent,
      type,
      realGeneId
    )
  } catch (err) {
    showSequenceModal(
      title,
      'Sequence loading failed',
      type,
      realGeneId
    )
  }
}

const showDownloadDialog = () => {
  downloadDialogVisible.value = true
}

const showCurrentTranscriptDownloadDialog = () => {
  downloadDialogVisible.value = true
}

const downloadSelectedData = () => {
  const dataTypes = downloadForm.value.dataTypes
  const format = downloadForm.value.format
  let content = ''
  
  if (!result.value) return
  
  if (dataTypes.includes('genomic') && result.value.gene_seq) {
    content += `>${result.value.IDs} genomic\n${result.value.gene_seq}\n\n`
  }
  if (dataTypes.includes('mrna') && result.value.mrna_seq) {
    content += `>${result.value.IDs} mrna\n${result.value.mrna_seq}\n\n`
  }
  if (dataTypes.includes('upstream') && result.value.upstream_seq) {
    content += `>${result.value.IDs} upstream\n${result.value.upstream_seq}\n\n`
  }
  if (dataTypes.includes('downstream') && result.value.downstream_seq) {
    content += `>${result.value.IDs} downstream\n${result.value.downstream_seq}\n\n`
  }
  if (dataTypes.includes('cdna') && result.value.cdna_seq) {
    content += `>${result.value.IDs} cdna\n${result.value.cdna_seq}\n\n`
  }
  if (dataTypes.includes('cds') && result.value.cds_seq) {
    content += `>${result.value.IDs} cds\n${result.value.cds_seq}\n\n`
  }
  if (dataTypes.includes('protein') && result.value.protein_seq) {
    content += `>${result.value.IDs} protein\n${result.value.protein_seq}\n\n`
  }
  
  downloadFile(content, `${result.value.IDs}_sequences.${format}`, format === 'fasta' ? 'text/fasta' : 'text/plain')
  downloadDialogVisible.value = false
}

const downloadFile = (content: string, filename: string, type: string) => {
  const blob = new Blob([content], { type: type })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.style.display = 'none'
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  // 延后释放 blob URL：同步 revoke 在部分浏览器会取消尚未开始的下载
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/** 下载本 GFF feature 的基因组序列（按坐标，调用后端 region_sequence） */
const downloadFeatureSequence = async (row: GffItem) => {
  // 参数校验：缺 genome/seqid/start/end 或 start>end 时提示，不发起无效请求
  if (!row.genome || !row.seqid || row.start === undefined || row.end === undefined) {
    ElMessage.warning('该 feature 缺少下载所需坐标或基因信息，无法下载序列')
    return
  }
  const start = Number(row.start)
  const end = Number(row.end)
  if (!Number.isFinite(start) || !Number.isFinite(end) || start < 1 || end < start) {
    ElMessage.warning('该 feature 坐标无效，无法下载序列')
    return
  }
  // strand 仅后端接受 +/-；GFF 原始可能为 '.'（未知），归一为 '+'
  const strand = (row.strand as string) === '.' ? '+' : (row.strand as string) || '+'

  const url = '/CottonOGD_api/api/v1/sequences/region/'
  try {
    const res = await httpInstance.post(url, {
      genome_id: row.genome,
      seqid: row.seqid,
      start,
      end,
      strand,
    })
    // http 拦截器已解包 v1 信封，res 即业务数据 {sequence}；同时兼容未解包形态
    const payload: any = res
    const sequence = payload?.sequence || payload?.data?.sequence || ''
    if (!sequence) {
      ElMessage.warning('该 feature 序列获取失败（可能坐标超出可用范围）')
      return
    }
    // 文件名：基因_类型——起始终止位置
    const geneName = row.geneid || row.seqid || 'feature'
    const typeName = row.type || 'feature'
    const filename = `${geneName}_${typeName}——${start}-${end}.fa`
    const fastaContent = `>${geneName} ${typeName}\n${sequence}\n`
    downloadFile(fastaContent, filename, 'text/plain')
  } catch (err: any) {
    // 优先展示后端返回的具体原因（如该基因组序列不可用），便于定位
    const msg = err?.response?.data?.message || err?.message || '序列下载失败'
    ElMessage.error(msg)
  }
}

const downloadGff = (format: string) => {
  let content = ''
  if (format === 'gff') {
    content = '##gff-version 3\n'
    gffData.value.forEach(item => {
      content += `${item.seqid || '.'}\t${item.source || '.'}\t${item.type || '.'}\t${item.start || '.'}\t${item.end || '.'}\t${item.score || '.'}\t${item.strand || '.'}\t${item.phase || '.'}\t${item.attributes || '.'}\n`
    })
  } else {
    content = 'seqid\tsource\ttype\tstart\tend\tscore\tstrand\tphase\tattributes\n'
    gffData.value.forEach(item => {
      content += `${item.seqid || ''}\t${item.source || ''}\t${item.type || ''}\t${item.start || ''}\t${item.end || ''}\t${item.score || ''}\t${item.strand || ''}\t${item.phase || ''}\t${item.attributes || ''}\n`
    })
  }
  downloadFile(content, `gene_gff.${format}`, 'text/plain')
}

const downloadExpressionData = () => {
  if (expressionData.value.length === 0) return
  
  let content = 'Gene ID\t' + expressionTissues.value.join('\t') + '\n'
  expressionData.value.forEach(row => {
    const values = expressionTissues.value.map(tissue => row[tissue] !== undefined ? row[tissue].toFixed(4) : '-')
    content += `${row.geneid}\t${values.join('\t')}\n`
  })
  downloadFile(content, 'gene_expression.txt', 'text/plain')
}

const router = useRouter()
const route = useRoute()

onMounted(() => {
  const db_id = route.query.db_id as string || route.params.id as string
  if (db_id) {
    fetchGeneData(db_id)
  }
})
</script>

<style scoped>
.result-container {
  position: relative;
}

.card-header-flex {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.structure-content {
  min-height: 400px;
}

.pdb-loading {
  padding: 20px;
}

.function-content {
  max-height: 400px;
  overflow-y: auto;
}

.annotation-section {
  margin-bottom: 16px;
}

.section-header {
  margin-bottom: 8px;
}

.annotation-link {
  color: #409eff;
  text-decoration: none;
  font-size: 14px;
}

.annotation-link:hover {
  text-decoration: underline;
}

.annotation-text {
  font-size: 14px;
  color: #666;
}

.annotation-list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.annotation-list-item {
  padding: 4px 0;
  font-size: 14px;
  line-height: 1.5;
}

.empty-state {
  padding: 20px;
  text-align: center;
}

.nav-tabs-container {
  width: 100%;
}

.nav-tabs {
  border-bottom: none;
}

.tab-icon {
  margin-right: 4px;
}

.tab-content {
  padding: 16px 0;
}

/* 注释表格工具栏：统一各注释标签页的表头布局 */
.annotation-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.annotation-count {
  font-size: 13px;
  color: #6c757d;
}

/* GO 注释按 BP / MF / CC 三类分节展示的样式 */
.go-category-section {
  margin-bottom: 16px;
}

.go-category-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
  font-size: 14px;
  font-weight: 600;
  color: #303133;
}

.go-category-tag {
  transform: scale(1.05);
}

.go-category-count {
  font-size: 12px;
  color: #6c757d;
}

.annotation-search {
  width: 280px;
}

/* 注释字典补全的字段展示 */
.dict-name {
  display: block;
  font-weight: 600;
  color: #303133;
}

.dict-desc {
  display: block;
  color: #606266;
}

.dict-raw {
  display: block;
  font-size: 12px;
  color: #909399;
}

@media (max-width: 768px) {
  .annotation-toolbar {
    flex-direction: column;
    align-items: stretch;
  }

  .annotation-search {
    width: 100%;
  }
}

.jbrowse-container {
  width: 100%;
  height: 400px;
  border: 1px solid #ddd;
  border-radius: 4px;
  overflow: hidden;
}

.jbrowse-iframe {
  width: 100%;
  height: 100%;
  border: none;
}

.annotation-title {
  margin-bottom: 12px;
}

.table-info {
  font-size: 14px;
  color: #666;
}

/* 共线性 / 同源标签页 */
.synteny-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}

.synteny-target-select {
  width: 220px;
}

.synteny-content,
.orthogroup-content {
  min-height: 320px;
  max-height: 640px;
  overflow: auto;
}
</style>