import {
  BoxGeometry, Color, CylinderGeometry, DirectionalLight, Fog, GridHelper, Group, HemisphereLight,
  Mesh, MeshStandardMaterial, PCFShadowMap, PerspectiveCamera, PlaneGeometry, Scene, SphereGeometry,
  Vector3, WebGLRenderer, type BufferGeometry, type Material, type Object3D,
} from "three"
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js"
import type { Card } from "./model"

type Params = Card["params"]
const rad = Math.PI/180
const palettes: Record<string, number[]> = {
  日光:[0xe9edf8,0xf4f3f1,0xfff6dc,0xdce9ff,0xa9acce,0xcad3de],
  暖调:[0xffe0ca,0xf5d3b8,0xffcd92,0xffe9d9,0xbf8f86,0xe4ad92],
  夜景:[0x1c233c,0x4b4e6b,0xffbc93,0x9bb5ff,0x3a426d,0x575579],
}

function shape(parent: Object3D, geometry: BufferGeometry, material: Material, x:number,y:number,z:number) {
  const mesh = new Mesh(geometry,material)
  mesh.castShadow=mesh.receiveShadow=true
  mesh.position.set(x,y,z)
  parent.add(mesh)
  return mesh
}

// Neutral, standing scale figures. The joints are defined in metres so a lens
// change preserves relative positions, headroom and perspective.
function mannequin(color:number) {
  const body=new Group()
  const clay=new MeshStandardMaterial({color,roughness:.64})
  const joint=new MeshStandardMaterial({color,roughness:.7})
  joint.color.multiplyScalar(.74)
  const ball=new SphereGeometry(1,26,18)
  function ellipsoid(x:number,y:number,z:number,w:number,h:number,d:number,mat=clay) {
    const m=shape(body,ball,mat,x,y,z)
    m.scale.set(w,h,d)
    return m
  }
  function limb(a:Vector3,b:Vector3,top:number,bottom:number) {
    const at=a.clone().lerp(b,.5)
    const mesh=shape(body,new CylinderGeometry(top,bottom,a.distanceTo(b),24),clay,at.x,at.y,at.z)
    mesh.quaternion.setFromUnitVectors(new Vector3(0,1,0),a.clone().sub(b).normalize())
  }
  ellipsoid(0,1.64,.018,.103,.132,.111)
  ellipsoid(0,1.62,.118,.025,.03,.025)
  ellipsoid(0,1.51,0,.058,.095,.058,joint)
  ellipsoid(0,1.31,0,.195,.205,.119)
  ellipsoid(0,1.125,0,.139,.16,.103,joint)
  ellipsoid(0,.985,0,.17,.135,.126)
  for(const s of [-1,1]) {
    const shoulder=new Vector3(s*.19,1.4,0)
    const elbow=new Vector3(s*.241,1.106,-.035)
    const wrist=new Vector3(s*.232,.852,.054)
    const hip=new Vector3(s*.092,.94,0)
    const knee=new Vector3(s*.116,.515,s*.045+.01)
    const ankle=new Vector3(s*.136,.116,s*.08-.02)
    limb(shoulder,elbow,.075,.049)
    limb(elbow,wrist,.055,.032)
    limb(hip,knee,.087,.059)
    limb(knee,ankle,.067,.039)
    ellipsoid(shoulder.x,shoulder.y,shoulder.z,.076,.077,.075)
    ellipsoid(elbow.x,elbow.y,elbow.z,.05,.055,.052,joint)
    ellipsoid(wrist.x,.804,.066,.041,.086,.048)
    ellipsoid(knee.x,knee.y,knee.z,.065,.061,.063,joint)
    ellipsoid(ankle.x,.067,ankle.z+.05,.061,.066,.136)
    ellipsoid(s*.099,1.633,.015,.015,.026,.018)
  }
  return body
}

function product() {
  const item=new Group()
  const pearl=new MeshStandardMaterial({color:0xf9f4ed,roughness:.36})
  const plum=new MeshStandardMaterial({color:0x7066b7,roughness:.4})
  const gold=new MeshStandardMaterial({color:0xf2a454,roughness:.28,metalness:.38})
  shape(item,new CylinderGeometry(.59,.59,.77,72),pearl,0,.385,0)
  shape(item,new CylinderGeometry(.592,.592,.024,72),gold,0,.752,0)
  shape(item,new RoundedBoxGeometry(.63,.74,.32,5,.075),plum,0,1.14,0)
  shape(item,new CylinderGeometry(.14,.14,.18,48),gold,0,1.584,0)
  const coin=shape(item,new CylinderGeometry(.097,.097,.009,48),pearl,0,1.16,.16)
  coin.rotation.x=Math.PI/2
  return item
}

export function createStage(width:number,height:number) {
  const canvas=document.createElement("canvas")
  const context=canvas.getContext("webgl2",{antialias:true,preserveDrawingBuffer:true})
  if (!context) throw new Error("浏览器未提供 WebGL 2，请开启硬件加速。已保存的参考图仍可查看。")
  const renderer=new WebGLRenderer({canvas,context,antialias:true,preserveDrawingBuffer:true})
  renderer.setSize(width,height,false)
  renderer.shadowMap.enabled=true
  renderer.shadowMap.type=PCFShadowMap
  const scene=new Scene(), camera=new PerspectiveCamera(42,width/height,.04,100)
  const sky=new Color()
  scene.background=sky
  scene.fog=new Fog(sky,7,29)
  const key=new DirectionalLight(0xfff3df,2.8)
  key.castShadow=true
  key.shadow.mapSize.set(1024,1024)
  Object.assign(key.shadow.camera,{left:-5,right:5,bottom:-5,top:5,near:.1,far:23})
  key.shadow.camera.updateProjectionMatrix()
  key.shadow.normalBias=.012
  key.shadow.bias=-.00015
  key.shadow.radius=3
  const fill=new HemisphereLight(0xfff8ee,0xb6a7af,1.83)
  const rim=new DirectionalLight(0xf5f4ff,1.35)
  rim.position.set(3,3,-4)
  const ground=new MeshStandardMaterial({color:0xf4f3f1})
  const floor=shape(scene,new PlaneGeometry(90,90),ground,0,0,0)
  floor.rotation.x=-Math.PI/2
  floor.castShadow=false
  const grid=new GridHelper(26,52,0x585b78,0x86859d)
  grid.position.y=.003
  grid.material.transparent=true
  grid.material.opacity=.32
  const a=mannequin(0x7565d0), b=mannequin(0xf09b5d), object=product()
  b.scale.setScalar(.951)
  const pale=new MeshStandardMaterial(), accent=new MeshStandardMaterial()
  const stage=new Group()
  for (let i=0;i<4;i++) shape(stage,new BoxGeometry(1.5,.26*(i+1),1.45),pale,-3.4+i*.36,.13*(i+1),-1.5-i*.44)
  shape(stage,new BoxGeometry(1.2,3.65,1.2),accent,-3.6,1.825,-4)
  shape(stage,new BoxGeometry(1.8,1.2,1.8),pale,3.55,.6,-2.6)
  shape(stage,new SphereGeometry(.64,44,32),accent,3.55,1.84,-2.6)
  scene.add(key,fill,rim,a,b,object,stage,grid)

  function render(p:Params,guides=false) {
    const [bg,floorColor,sun,ambient,wall,block]=palettes[p.light]
    sky.setHex(bg)
    scene.fog!.color.copy(sky)
    ground.color.setHex(floorColor)
    key.color.setHex(sun)
    fill.color.setHex(ambient)
    accent.color.setHex(wall)
    pale.color.setHex(block)
    const night=p.light==="夜景"
    fill.intensity=night ? .78 : 1.9
    key.intensity=night?2.1:2.65
    rim.color.setHex(night?0x879fff:0xfff5f0)
    rim.intensity=night?3.1:1.2
    const angle=+p.key_light*rad
    key.position.set(Math.sin(angle)*6,6.5,Math.cos(angle)*6)
    grid.visible=guides
    a.visible=p.setup!=="产品陈列"
    b.visible=p.setup==="双人对话"
    object.visible=!a.visible
    const primary=a.visible?a:object
    primary.position.set(+p.a_x,0,+p.a_z)
    primary.rotation.y=+p.a_turn*rad
    b.position.set(+p.b_x,0,+p.b_z)
    b.rotation.y=+p.b_turn*rad

    const orbit=+p.azimuth*rad, rise=+p.pitch*rad
    const range=+p.distance*Math.cos(rise)
    camera.position.set(+p.aim_x+Math.sin(orbit)*range,Math.max(.09,+p.aim_y+Math.sin(rise)*+p.distance),
      Math.cos(orbit)*range)
    camera.lookAt(+p.aim_x,+p.aim_y,0)
    camera.setFocalLength(+p.focal)
    renderer.render(scene,camera)
  }
  function dispose() {
    const resources = new Set<Material | BufferGeometry>()
    scene.traverse(child=>{
      if(child instanceof Mesh || child instanceof GridHelper) {
        resources.add(child.geometry)
        for (const m of [child.material].flat()) resources.add(m)
      }
    })
    resources.forEach(r=>r.dispose())
    key.shadow.dispose()
    renderer.dispose()
    renderer.forceContextLoss()
  }
  return {canvas,render,dispose}
}
