// 引入Pinia
import { defineStore } from 'pinia'
import httpInstance from '@/utils/http.js'
import { parseMaybeJson } from '@/api/index'

// 定义类型
interface FamilyInfo {
  name: string
  count: number
}

interface FamilyItem {
  TF_name?: string
  TF_class?: string
  geneid?: string
  id?: number
  [key: string]: any
}

interface ApiResponse {
  family_info: string
  family_list: string
}

// 创建家族信息store
export const useFamilyStore = defineStore('family', {
  state: () => ({
    // 家族信息列表
    familyInfo: [] as FamilyInfo[],
    // 家族列表数据
    familyList: [] as FamilyItem[],
    // 选择的基因组
    selectedGenome: '',
    // 选择的类别
    selectedClass: '',
    // 加载状态
    loading: false,
    // 错误信息
    error: null as string | null,
    // === 基因详情页用：按基因组缓存 TF/TR/kinase 三类家族，便于跨三类查找基因所属家族 ===
    geneFamilyIndex: {} as Record<string, FamilyItem[]>,
    geneFamilyIndexGenome: '',
    geneFamilyIndexLoading: false
  }),
  
  getters: {
    // 获取所有家族名称
    familyNames: (state) => {
      return state.familyInfo.map(family => family.name)
    },
    
    // 获取家族数量
    familyCount: (state) => {
      return state.familyInfo.length
    },

    // 跨 TF / TR / kinase 三类查找基因所属家族名（geneid 前缀匹配，兼容 .1 版本后缀）
    geneFamilyOf: (state) => (geneId: string): string => {
      const id = (geneId || '').trim()
      if (!id) return ''
      for (const cls of ['TF', 'TR', 'kinase']) {
        const list = state.geneFamilyIndex[cls] || []
        const hit = list.find((f) => {
          const fid = f.geneid || ''
          return fid === id || fid.startsWith(id + '.') || id.startsWith(fid + '.')
        })
        if (hit) return hit.TF_name || hit.class_name || ''
      }
      return ''
    }
  },
  
  actions: {
    // 初始化方法
    initialize() {
      // 不再自动获取数据，等待基因组选择后再获取
    },
    
    // 从后端获取家族数据
    async fetchFamilies() {
      // 检查是否已选择基因组和类别
      if (!this.selectedGenome || !this.selectedClass) {
        console.log('No genome or class selected, skipping fetch')
        return
      }
      
      this.loading = true
      this.error = null
      try {
        // 构建请求参数
        const requestParams = {
          selectedGenome: this.selectedGenome,
          Class: this.selectedClass
        }
        
        console.log('Family request params:', requestParams)
        
        const data = await httpInstance.post('/CottonOGD_api/api/v1/meta/families/', requestParams) as ApiResponse
        console.log('Family data from API:', data)
        
        // 处理后端返回的家族信息
        // v1 返回数组；旧后端是 JSON 字符串，两种都兼容
        const familyInfo = parseMaybeJson<FamilyInfo[]>(data.family_info, [])
        this.familyInfo = familyInfo
        
        // 处理后端返回的家族列表
        const familyList = parseMaybeJson<FamilyItem[]>(data.family_list, [])
        this.familyList = familyList
        
        console.log('Processed family info:', this.familyInfo)
        console.log('Processed family list:', this.familyList)
      } catch (error: any) {
        console.error('Error fetching families in store:', error)
        this.error = error.message
        this.familyInfo = []
        this.familyList = []
      } finally {
        this.loading = false
      }
    },
    
    // 基因详情页：按基因组一次性拉取 TF / TR / kinase 三类家族并缓存（同一个基因组只拉一次）
    async ensureGeneFamilyIndex(genome: string) {
      const g = (genome || '').trim()
      if (!g) return
      // 命中缓存：已是该基因组且三类都已就绪
      if (
        this.geneFamilyIndexGenome === g &&
        this.geneFamilyIndex.TF &&
        this.geneFamilyIndex.TR &&
        this.geneFamilyIndex.kinase
      ) {
        return
      }

      // 切换基因组时清空旧索引
      if (this.geneFamilyIndexGenome !== g) {
        this.geneFamilyIndex = {}
        this.geneFamilyIndexGenome = g
      }

      this.geneFamilyIndexLoading = true
      try {
        // 后端 family 接口需同时给 genome + Class 才按类过滤，故三类分别请求
        const classes = ['TF', 'TR', 'kinase']
        const results = await Promise.all(
          classes.map(async (cls) => {
            try {
              const data = (await httpInstance.post(
                '/CottonOGD_api/api/v1/meta/families/',
                { selectedGenome: g, Class: cls }
              )) as ApiResponse
              return [cls, parseMaybeJson<FamilyItem[]>(data.family_list, [])] as const
            } catch (error: any) {
              console.error(`Error fetching ${cls} families:`, error)
              return [cls, [] as FamilyItem[]] as const
            }
          })
        )
        // 仅当基因组未变化时写入，避免快速切换基因组时的竞态
        if (this.geneFamilyIndexGenome === g) {
          const index: Record<string, FamilyItem[]> = {}
          for (const [cls, list] of results) index[cls] = list
          this.geneFamilyIndex = index
        }
      } finally {
        this.geneFamilyIndexLoading = false
      }
    },

    // 重置store
    reset() {
      this.familyInfo = []
      this.familyList = []
      this.selectedGenome = ''
      this.selectedClass = ''
      this.loading = false
      this.error = null
      this.geneFamilyIndex = {}
      this.geneFamilyIndexGenome = ''
      this.geneFamilyIndexLoading = false
    }
  }
})
