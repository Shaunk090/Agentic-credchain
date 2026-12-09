const mongoose=require('mongoose');
const userSchema=mongoose.Schema({
    firstName:{
        type:String,
        required:true
    },
    lastName:{
        type:String,
        required:true
    },
    aadhar:{
        type:Number,
        required:true
    },
    PAN:{
        type:String,
        required:true
    },
    mobileNo:{
        type:String,
        required:true
    },
    platform:{
        type:String,
        required:true
    },
    address:{
        type:String,
        required:true  
    },
    email:{
        type:String,
        required:true
    },
    details: [
        {
          type: mongoose.Schema.Types.ObjectId,
          ref: 'Detail'
        }
      ]
    

})

module.exports=mongoose.model('user',userSchema);