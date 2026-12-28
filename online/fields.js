const fields = {
  order: {
    '订单号': ['订单号', '订单编号', 'order id', 'order no', 'order number'],
    '预订编号': ['预订编号', '预订号', 'booking id', 'booking reference', 'booking reference id', 'booking no', 'booking number'],
    '订单状态': ['订单状态', 'order status', 'booking status'],
    '乘客姓名': ['乘客姓名', '乘客', 'passenger', 'passenger name', 'lead participant'],
    '乘客电话': ['乘客电话', 'passenger phone', 'passenger mobile', 'lead person mobile'],
    '乘客邮箱': ['乘客邮箱', 'passenger email', 'lead person email'],
    '下单时间': ['下单时间', 'booked on', 'booking timestamp'],
    '乘客人数': ['乘客人数', '人数', 'passenger count', 'passengers', 'pax'],
  },
  driver: {
    '司机姓名': ['司机姓名', '司机', '驾驶员', 'driver', 'driver name'],
    '司机编号': ['司机编号', 'driver id'],
    '司机电话': ['司机电话', 'driver phone', 'driver mobile', 'driver contact'],
    '车牌号': ['车牌', '车牌号', 'vehicle plate', 'plate number', 'license plate', 'licence plate'],
    '车型': ['车型', 'vehicle type', 'vehicle model', 'vehicle information'],
  },
  trip: {
    '接送类型': ['接送类型', 'transfer type', 'service type'],
    '行程编号': ['行程编号', 'trip id', 'trip number'],
    '接送日期': ['接送日期', '接车日期', 'pickup date', 'pick up date'],
    '接车时间': ['接车时间', '上车时间', 'pickup time', 'pick up time', 'pickup datetime'],
    '上车地点': ['上车地点', '接车地点', '上车地址', 'pickup', 'pickup location', 'pick up location', 'pickup address'],
    '下车地点': ['下车地点', '目的地', '下车地址', 'dropoff', 'drop off', 'drop off location', 'dropoff location', 'dropoff address', 'destination'],
    '航班号': ['航班号', 'flight no', 'flight number', 'flight'],
  },
};

export default fields;
