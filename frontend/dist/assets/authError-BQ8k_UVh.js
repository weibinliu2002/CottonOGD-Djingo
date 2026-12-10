function a(s,t){if(typeof s!="object"||s===null)return t;const e=s;return e.response?.data?.error?.message||e.response?.data?.message||e.response?.data?.detail||e.message||t}export{a as g};
