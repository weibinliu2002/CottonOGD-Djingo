# -*- coding: utf-8 -*-
# @Time : 2019/10/25 10:46
# @Author : Zhongyi Hua
# @FileName: parse_eggNOG.py
# @Usage: """non-module organisms are always lack of KEGG and GO information. A convenient method is use eggNOG server
#            to annotate. This script is used for parse the eggNOG result to a user friendly format which could be
#            directly applied in clusterProfile R package"""
# @E-mail: njbxhzy@hotmail.com

import pandas as pd
import numpy as np
import argparse
import requests
import re
import os
from pathlib import Path
import pronto  # 需要安装: pip install pronto

headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:65.0) Gecko/20100101 Firefox/65.0"}

# KEGG 缩写 -> NCBI Taxon ID 映射字典 (基于用户提供的近缘物种列表)
KEGG_TO_TAXON = {
 #   "tcc": 3641,    # Theobroma cacao
    "gra": 29730,   # Gossypium raimondi
    "ghi": 3635,    # Gossypium hirsutum
    "gab": 29729,   # Gossypium arboreum
  #  "hsyr": 184756, # Hibiscus syriacus
  #  "dzi": 94803,   # Durio zibethinus
  #  "egr": 81981,   # Eucalyptus grandis
  #  "rarg": 184754, # Rhodamnia argentea
    # 常用模式植物
    "ath": 3702,    # Arabidopsis thaliana
  #  "osa": 39947,   # Oryza sativa
  #  "ath":4097,
}


def get_html(url):
    resp = requests.get(url, headers=headers)
    return resp.text


def get_taxon_ids(org_list):
    """
    将用户输入的 KEGG 缩写列表转换为 NCBI Taxon ID 列表
    """
    taxon_ids = []
    for org in org_list:
        if org in KEGG_TO_TAXON:
            taxon_ids.append(str(KEGG_TO_TAXON[org]))
        elif org in ['Animals', 'Plants', 'Fungi', 'all']:
            return [] 
        else:
            print(f"Warning: Organism '{org}' not in KEGG_TO_TAXON mapping. Skipping GO species filter for this organism.")
    return taxon_ids


def own_mapdb(org_list: list):
    """
    Pick map num based on user prefer
    :param org_list:organism name list (KEGG abb). eg. ["ath","osa","dosa",.....]
    :return: own_maplist: The picked map num: eg. [map0001,map0002,.....,map1111]
    """
    if (len(org_list) == 1) and org_list[0] in ['Animals', 'Plants', 'Fungi']:
        tmp = get_html("https://rest.kegg.jp/list/organism")
        tmp = list(map(lambda x: x.split("\t"), tmp.strip().split("\n")))
        org_list = [line[1] for line in tmp if line[3].split(';')[1] == org_list[0]]        
    if not org_list == ["all"]:
        map_set = set()
        for org in org_list:
            tmp = get_html("https://rest.kegg.jp/list/pathway/"+org)
            tmp = list(map(lambda x: x.split("\t"), tmp.strip().split("\n")))
            tmp_df = pd.DataFrame(tmp, columns=["pathway", "description"]).dropna()
            map_set = map_set.union(set(tmp_df.pathway.apply(lambda x: re.search("[0-9]{5}", str(x)).group())))
        map_list = list(map(lambda x: "map"+x, list(map_set)))
        return map_list
    else:
        return None


def get_KEGGmap(own_maplist:list):
    """
    INPUT:own_maplist: The picked map num: eg. [map0001,map0002,.....,map1111]
    :return: KO2map_df:columns: [KO,pathway]
             KEGGmap_df: columns: [pathway, description]
    """
    # KEGG map description
    KEGGmap = get_html("https://rest.kegg.jp/list/pathway/")
    KEGGmap = list(map(lambda x: x.split("\t"), KEGGmap.split("\n")))
    KEGGmap_df = pd.DataFrame(KEGGmap, columns=["pathway", "description"]).dropna()
    KEGGmap_df["pathway"] = KEGGmap_df.pathway.apply(lambda x: x.strip("path:"))
    # KEGG KO2map
    KO2map = get_html("https://rest.kegg.jp/link/pathway/ko")
    KO2map = list(map(lambda x: x.split("\t"), KO2map.split("\n")))
    KO2map_df = pd.DataFrame(KO2map, columns=["ko", "pathway"]).dropna()
    KO2map_df["pathway"] = KO2map_df.pathway.apply(lambda x: x.strip("path:"))
    KO2map_df["KO"] = KO2map_df.ko.apply(lambda x: x.strip("ko:"))
    if own_maplist:
        KEGGmap_df = KEGGmap_df[KEGGmap_df["pathway"].isin(own_maplist)]
        KO2map_df = KO2map_df[KO2map_df["pathway"].isin(own_maplist)]
    return KO2map_df, KEGGmap_df


def parse_KO_f1(query_line):
    """
    :param query_line: a line in eggNOG annotation file which contains a query result
    :return:  a dict for parse_KO function. eg. {"gene":gene name,"KO": KO}
    """
    KO_list = [i for i in map(lambda x: x.lstrip("ko:"), query_line["KEGG_ko"].split(","))]
    return {"gene": query_line["Query"], "KO": KO_list}


def parse_KO(df4parse, org_list):
    """
    parse the KEGG part in eggNOG annotation file
    :param df4parse: the pd.Dataframe object directly comes from the eggNOG annotation file(skip the comment lines, of course)
    :return:the parsed KEGG annotation in pd.Dataframe.
    """
    KO2map, KEGGmap = get_KEGGmap(own_mapdb(org_list))
    gene2KO = df4parse[["Query", "KEGG_ko"]].dropna().apply(parse_KO_f1, axis=1, result_type="expand")
    gene2KO = pd.DataFrame({'gene': gene2KO.gene.repeat(gene2KO["KO"].str.len()), 'KO': np.concatenate(gene2KO["KO"].values)})
    gene2map = pd.merge(gene2KO, KO2map, on="KO", how="left")
    gene2map = pd.merge(gene2map, KEGGmap, on="pathway", how="left")
    return gene2map.dropna()


def parse_GO_f1(query_line):
    """
    :param query_line: a line in eggNOG annotation file which contains a query result
    :return:  a dict for parse_GO function. eg. {"gene":gene name,"GO": GO}
    """
    GO_list = [i for i in query_line["GOs"].split(",")]
    return {"gene": query_line["Query"], "GO": GO_list}


def get_animal_disease_go_terms(obo_path):
    """
    解析 OBO 文件，提取动物特有/疾病相关的 GO term 集合
    策略：1. 提取 disease 及其所有子节点；2. 补充动物特有生理过程根节点
    """
    try:
        ont = pronto.Ontology(obo_path)
    except Exception as e:
        print(f"Error loading OBO file with pronto: {e}")
        return set()

    # 需要剔除的根节点（疾病及动物特有系统过程）
    filter_roots = [
        "GO:0042221", # disease
        "GO:0003006", # reproductive process (动物特有方式)
        "GO:0003008", # system process (如神经系统、体液调节)
        "GO:0050877", # nervous system process
        "GO:0050878", # regulation of body fluid levels
    ]
    
    filter_set = set()
    for root_id in filter_roots:
        try:
            root_term = ont.get_term(root_id)
        except (KeyError, AttributeError):
            root_term = None
        if root_term is None:
            continue
        # 根节点本身 + 其所有子类
        filter_set.add(root_id)
        filter_set.update(sub.id for sub in root_term.subclasses())
            
    return filter_set


def parse_GO(df4parse, GO_path, org_list):
    """
    parse the GO part in eggNOG annotation file
    :param df4parse: the pd.Dataframe object directly comes from the eggNOG annotation file(skip the comment lines, of course)
    :param org_list: 用户输入的物种列表，用于转Taxon ID
    :return:the parsed GO annotation in pd.Dataframe.
    """
    gene2GO = df4parse[["Query", "GOs"]].dropna().apply(parse_GO_f1, axis=1, result_type="expand")
    gene2GO = pd.DataFrame(
        {'gene': gene2GO.gene.repeat(gene2GO["GO"].str.len()), 'GO': np.concatenate(gene2GO["GO"].values)})

    # ---- 1. 过滤动物/疾病相关的 GO term ----
    animal_disease_go_set = get_animal_disease_go_terms(GO_path)
    if animal_disease_go_set:
        gene2GO = gene2GO[~gene2GO["GO"].isin(animal_disease_go_set)]

    # ---- 2. 使用 pronto 正确解析 OBO 文件获取 name 和 namespace ----
    try:
        ont = pronto.Ontology(GO_path)
        go_records = []
        for term in ont.terms():
            go_records.append({'GO': term.id, 'name': term.name, 'namespace': term.namespace})
        go_df = pd.DataFrame(go_records)
    except Exception as e:
        print(f"Error parsing OBO for DataFrame: {e}")
        return pd.DataFrame()

    gene2GO = pd.merge(gene2GO, go_df, on="GO", how="left")

    # ---- 3. 关键词黑名单兜底过滤 ----
    # 针对名称中仍包含明显动物/疾病特征的 term 进行正则剔除
    blacklist = r'cancer|tumor|tumour|carcinoma|inflammation|inflammatory|immune|immunity|antibody|antigen|lymphocyte|macrophage|phagocytosis|virus|viral|infection|sepsis|nerve|neural|brain|synapse|hormone|endocrine'
    gene2GO = gene2GO[~gene2GO['name'].str.contains(blacklist, case=False, na=False, regex=True)]

    return gene2GO.dropna()


def check_column(_file):
    """Locate the Query / GOs / KEGG_ko columns of an eggNOG-mapper annotation file."""
    go_idx = kegg_idx = None
    with open(_file) as f_in:
        for line in f_in:
            if line.startswith("#"):
                continue
            for _idx, item in enumerate(line.rstrip("\n").split('\t')):
                if item.startswith("GO:"):
                    go_idx = _idx
                elif item.startswith("ko:"):
                    kegg_idx = _idx
            break
    if go_idx is None or kegg_idx is None:
        raise ValueError("Cannot locate the GOs / KEGG_ko columns in %s" % _file)
    return 0, go_idx, kegg_idx


def main(input_file:Path, out_dir: Path, go_file: Path, org_list:list):
    file4parse = pd.read_csv(input_file,
                             sep="\t",
                             comment="#",
                             usecols=check_column(input_file),
                             names=['Query', 'GOs', "KEGG_ko"])
                             #names=['Query', 'GOs'])
    file4KO = parse_KO(file4parse, org_list)[["gene", "KO", "pathway", "description"]]
    
    # 传入 org_list 以便未来可能需要的物种级别过滤，当前主要用于疾病过滤
    file4GO = parse_GO(file4parse, go_file, org_list)
    
    if not os.path.exists(out_dir):
        os.mkdir(out_dir)
    file4KO.to_csv(os.path.join(out_dir, "KOannotation.tsv"), sep="\t", index=False)
    file4GO.to_csv(os.path.join(out_dir, "GOannotation.tsv"), sep="\t", index=False)


if __name__ == '__main__':

    parser = argparse.ArgumentParser(description="This is the script for parsing eggNOGv2 annotation file to the file \
                                                  which ClusterProfile need")
    parser.add_argument('-i', '--input_file', required=True, default=Path,
                        help='<filepath>  The eggNOG annotation file')
    parser.add_argument('-g', '--go_file', required=True, default=Path,
                        help='<filepath>  The GO database file(go-basic.obo)')
    parser.add_argument('-O', '--org_list', default="all", type=str,
                        help='<organism name>  The reference organisms in KEGG database(use KEGG abb. please) or one of Animals/Plants/Fungi. If not \
                        specified, it will use all pathway.')
    parser.add_argument('-o', '--output_directory', required=True, default=Path,
                        help='<dirpath>  the directory for results')
    args = parser.parse_args()
    main(args.input_file, args.output_directory, args.go_file, args.org_list.split(","))


